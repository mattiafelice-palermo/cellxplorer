"""Golden analysis regression corpus tests (Spec 015)."""
from __future__ import annotations
from backend.app.services.filesystem_cleanup import TemporaryDirectory, remove_tree

import copy
import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_PRIOR_DATA = os.environ.get("CELLXPLORER_DATA")
_MODULE_DATA_ROOT = Path(tempfile.mkdtemp(prefix="cellxplorer-golden-test-")).resolve()
os.environ["CELLXPLORER_DATA"] = str(_MODULE_DATA_ROOT)
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

import golden_analysis_support  # noqa: E402
from golden_analysis_support import (  # noqa: E402
    ComparisonError,
    NonFiniteProjectionError,
    REQUIRED_CYCLES_BASELINE_METRICS,
    REQUIRED_CYCLES_BASELINE_QUANTITIES,
    REQUIRED_CYCLES_NORMALIZATION_QUANTITIES,
    compare_values,
    fixture_root,
    load_manifest,
    project_result,
    required_raw_columns,
    verify_source_binaries,
)


class GoldenAnalysisCorpusTests(unittest.TestCase):
    env: golden_analysis_support.GoldenFixtureEnvironment

    @classmethod
    def setUpClass(cls):
        cls.manifest = load_manifest()
        cls.root = fixture_root()
        verify_source_binaries(cls.manifest, cls.root)
        try:
            cls.env = golden_analysis_support.GoldenFixtureEnvironment.create(
                data_root=_MODULE_DATA_ROOT,
            )
        except Exception:
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            cls.env.close()
        finally:
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)
            if _MODULE_DATA_ROOT.exists():
                raise AssertionError(f"module data root was not cleaned: {_MODULE_DATA_ROOT}")

    def test_manifest_has_four_source_binaries(self):
        sources = self.manifest["sources"]
        self.assertEqual(len(sources), 4)
        keys = {source["key"] for source in sources}
        self.assertEqual(
            keys,
            {"cycles_time_steps", "dcir", "chargeability", "rate_capability"},
        )
        families = {
            source["key"]: set(source["families"])
            for source in sources
        }
        self.assertEqual(families["cycles_time_steps"], {"cycles", "time_capacity", "steps"})
        self.assertEqual(families["dcir"], {"dcir"})
        self.assertEqual(families["chargeability"], {"chargeability"})
        self.assertEqual(families["rate_capability"], {"rate_capability"})

    def test_manifest_metadata_is_trimmed(self):
        for source in self.manifest["sources"]:
            self.assertNotIn("metadata", source)
        for cell in self.manifest["entities"]["cells"]:
            metadata = cell.get("metadata") or {}
            for key in metadata:
                self.assertIn(
                    key,
                    golden_analysis_support.ALLOWED_CELL_METADATA_KEYS,
                    msg=f"unexpected metadata key {key!r}",
                )
                self.assertFalse(key.startswith("raw."))

    def test_shared_cycles_source_used_by_three_families(self):
        case_keys = {
            case["id"]: set(case["source_keys"])
            for case in self.manifest["cases"]
        }
        shared = case_keys["cycles_baseline"]
        self.assertIn("cycles_time_steps", shared)
        self.assertIn("cycles_time_steps", case_keys["time_capacity_baseline"])
        self.assertIn("cycles_time_steps", case_keys["steps_baseline"])

    def test_parsed_dimensions_match_manifest(self):
        from app.models import SourceFile

        seen: set[str] = set()
        for source in self.manifest["sources"]:
            digest = source["sha256"]
            if digest in seen:
                continue
            seen.add(digest)
            sf = self.env.db.query(SourceFile).filter_by(hash=digest).one()
            self.assertEqual(sf.row_count, source["row_count"])
            self.assertEqual(sf.cycle_count, source["cycle_count"])
            self.assertTrue(sf.header_meta)

    def test_each_unique_binary_parsed_once_per_module(self):
        unique_hashes = {source["sha256"] for source in self.manifest["sources"]}
        self.assertEqual(set(self.env.timeseries_parse_counts), unique_hashes)
        for digest in unique_hashes:
            self.assertEqual(self.env.timeseries_parse_counts[digest], 1)

    def test_cases_match_expected_projections(self):
        for case in self.manifest["cases"]:
            with self.subTest(case=case["id"]):
                expected = json.loads((self.root / case["expected_path"]).read_text(encoding="utf-8"))
                actual = self.env.run_case(case)
                profile = golden_analysis_support.comparison_profile(self.manifest, case)
                compare_values(expected, actual, profile=profile)

    def test_protocol_dependent_cases_are_non_empty(self):
        checks = {
            "steps_baseline": lambda result: result["cell_series"][0]["n_blocks"] > 0,
            "dcir_baseline": lambda result: (
                {series.get("direction") for series in result["cell_series"]}
                >= {"charge", "discharge"}
                and all(series["n_measurements"] > 0 for series in result["cell_series"])
            ),
            "chargeability_baseline": lambda result: bool(result.get("matches")),
            "rate_capability_baseline": lambda result: bool(result.get("points")),
        }
        for case_id, predicate in checks.items():
            case = next(item for item in self.manifest["cases"] if item["id"] == case_id)
            with self.subTest(case=case_id):
                self.assertTrue(predicate(self.env.run_case(case)))

    def test_dcir_has_charge_and_discharge_series(self):
        case = next(item for item in self.manifest["cases"] if item["id"] == "dcir_baseline")
        result = self.env.run_case(case)
        by_direction = {series["direction"]: series for series in result["cell_series"]}
        self.assertIn("charge", by_direction)
        self.assertIn("discharge", by_direction)
        for direction, series in by_direction.items():
            with self.subTest(direction=direction):
                self.assertGreater(series["n_measurements"], 0)
                self.assertTrue(any(value is not None for value in series["quantities"]["dcir_mohm"]))
                self.assertTrue(
                    any(value is not None for value in series["quantities"]["dcir_change_pct"])
                )
                self.assertEqual(len(series["measurement_meta"]), series["n_measurements"])

    def test_cycles_baseline_keeps_required_scientific_keys(self):
        case = next(item for item in self.manifest["cases"] if item["id"] == "cycles_baseline")
        result = self.env.run_case(case)
        series = result["cell_series"][0]
        self.assertTrue(REQUIRED_CYCLES_BASELINE_QUANTITIES <= set(series["quantities"]))
        self.assertTrue(REQUIRED_CYCLES_BASELINE_METRICS <= set(series["metrics"]))

    def test_cycles_normalization_keeps_specific_and_context(self):
        case = next(item for item in self.manifest["cases"] if item["id"] == "cycles_normalization")
        result = self.env.run_case(case)
        series = result["cell_series"][0]
        self.assertTrue(REQUIRED_CYCLES_NORMALIZATION_QUANTITIES <= set(series["quantities"]))
        self.assertIn("n_cycles", series["metrics"])
        self.assertNotIn("charge_capacity_mah", series["quantities"])
        self.assertIn("charge_capacity_mah_g", series["quantities"])

    def test_normalization_and_derivative_differ_from_baselines(self):
        loaded = {
            case["id"]: self.env.run_case(case)
            for case in self.manifest["cases"]
            if case["id"]
            in {
                "cycles_baseline",
                "cycles_normalization",
                "time_capacity_baseline",
                "time_capacity_derivative",
            }
        }
        self.assertNotEqual(loaded["cycles_normalization"], loaded["cycles_baseline"])
        deriv = loaded["time_capacity_derivative"]["cell_traces"][0]
        base = loaded["time_capacity_baseline"]["cell_traces"][0]
        self.assertTrue(deriv.get("derivative_y"))
        self.assertNotEqual(deriv.get("derivative_y"), base.get("derivative_y"))

    def test_project_result_rejects_non_finite_values(self):
        with self.assertRaises(NonFiniteProjectionError):
            project_result({"value": math.nan})
        with self.assertRaises(NonFiniteProjectionError):
            project_result({"value": math.inf})

    def test_project_result_excludes_display_refinement_metadata(self):
        projected = project_result(
            {
                "cell_traces": [
                    {
                        "display_x": [0.0, 1.0],
                        "voltage_v": [3.4, 3.6],
                        "display_sampled": True,
                        "display_break_before": [1],
                        "display_cycle_spans": {"1": [0.0, 1.0]},
                    }
                ]
            }
        )
        trace = projected["cell_traces"][0]
        self.assertEqual(trace["display_x"], [0.0, 1.0])
        self.assertEqual(trace["voltage_v"], [3.4, 3.6])
        self.assertTrue(
            {
                "display_sampled",
                "display_break_before",
                "display_cycle_spans",
            }.isdisjoint(trace)
        )

    def test_non_finite_production_shaped_result_fails_projection_path(self):
        shaped = {
            "type": "cycles",
            "cell_series": [
                {
                    "cell_id": 101,
                    "quantities": {"charge_capacity_mah": [1.0, math.nan]},
                    "metrics": {"n_cycles": 2},
                }
            ],
        }
        with self.assertRaises(NonFiniteProjectionError):
            project_result(shaped, projection="cycles_absolute")

    def test_rate_guidance_projection_excludes_only_cell_diagnostics(self):
        shaped = {
            "type": "rate_capability",
            "cells": [{
                "cell_id": 1, "cell_name": "Example",
                "families": {"charge": {"status": "matched", "rate_count": 3}},
                "recognition_evidence": {"missing_nominal_rate_step_count": 0},
            }],
            "points": [{"rate_c": 1.0, "capacity_mah": 42.0}],
            "comparison": {"reference_rate_c": 0.2, "points": [{"asymmetry_ratio": 1.1}]},
            "config": {"min_points": 3},
            "recognition_evidence": {"unrelated_top_level_contract": 1},
        }
        original = copy.deepcopy(shaped)
        expected = copy.deepcopy(shaped)
        expected["cells"][0].pop("recognition_evidence")
        projected = project_result(shaped)
        self.assertEqual(projected, expected)
        self.assertEqual(shaped, original)
        changed = copy.deepcopy(projected)
        changed["points"][0]["capacity_mah"] = 43.0
        with self.assertRaises(ComparisonError):
            compare_values(expected, changed)
        changed = copy.deepcopy(projected)
        changed["cells"][0]["families"]["charge"]["status"] = "not_detected"
        with self.assertRaises(ComparisonError):
            compare_values(expected, changed)
        shaped["type"] = "another_family"
        self.assertIn("recognition_evidence", project_result(shaped)["cells"][0])

    def test_comparator_reports_precise_path(self):
        expected = {"metrics": {"ce_pct": 99.1}}
        actual = {"metrics": {"ce_pct": 99.2}}
        with self.assertRaises(ComparisonError) as ctx:
            compare_values(expected, actual)
        self.assertIn("metrics.ce_pct", str(ctx.exception))

    def test_nan_values_fail(self):
        with self.assertRaises(ComparisonError):
            compare_values({"value": 1.0}, {"value": math.nan})

    def test_missing_expected_file_fails_usefully(self):
        case = dict(self.manifest["cases"][0])
        case["expected_path"] = "expected/does-not-exist.json"
        with self.assertRaises(golden_analysis_support.ManifestError):
            golden_analysis_support.load_case_expected(self.root, case)

    def test_missing_spec_file_fails_usefully(self):
        case = dict(self.manifest["cases"][0])
        case["spec_path"] = "specs/does-not-exist.json"
        with self.assertRaises(golden_analysis_support.ManifestError):
            golden_analysis_support.load_case_spec(self.root, case)

    def test_missing_source_binary_fails_usefully(self):
        manifest = copy.deepcopy(self.manifest)
        manifest["sources"][0]["binary_path"] = "sources/missing.ndax"
        with self.assertRaises(golden_analysis_support.ManifestError):
            verify_source_binaries(manifest, self.root)

    def test_live_database_is_not_used(self):
        live_root = (Path.home() / ".cellxplorer").resolve()
        self.assertNotEqual(_MODULE_DATA_ROOT, live_root)
        self.assertEqual(self.env.data_root.resolve(), _MODULE_DATA_ROOT)

    def test_caches_stay_under_module_data_root(self):
        cache_root = _MODULE_DATA_ROOT / "cache"
        self.assertTrue(cache_root.is_dir())
        cache_files = list(cache_root.rglob("*.parquet"))
        self.assertGreater(len(cache_files), 0)
        for path in cache_files:
            self.assertTrue(path.resolve().is_relative_to(_MODULE_DATA_ROOT.resolve()))

    def test_required_raw_columns_and_dtypes(self):
        from app.models import SourceFile

        seen: set[str] = set()
        for source in self.manifest["sources"]:
            digest = source["sha256"]
            if digest in seen:
                continue
            seen.add(digest)
            sf = self.env.db.query(SourceFile).filter_by(hash=digest).one()
            raw = golden_analysis_support.cache.load_raw(
                sf.hash,
                sf.parser_version or golden_analysis_support.parsing.PARSER_VERSION,
            )
            self.assertIsNotNone(raw)
            golden_analysis_support.assert_raw_frame_schema(raw, source_key=source["key"])
            for column in required_raw_columns():
                self.assertIn(column, raw.columns)

    def test_normal_tests_do_not_invoke_corpus_generation(self):
        builder = _load_builder()
        with mock.patch.object(builder, "export_corpus") as export_mock, mock.patch.object(
            builder, "refresh_expected"
        ) as refresh_mock, mock.patch.object(builder, "write_expected_outputs") as write_mock:
            for case in self.manifest["cases"][:2]:
                self.env.run_case(case)
            export_mock.assert_not_called()
            refresh_mock.assert_not_called()
            write_mock.assert_not_called()


def _load_builder():
    path = ROOT / "scripts" / "build_golden_analysis_corpus.py"
    spec = importlib.util.spec_from_file_location("build_golden_analysis_corpus", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class RoutineGoldenTests(unittest.TestCase):
    """Compare the shortened inputs to projections from the approved originals."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(golden_analysis_support.restore_data_root_binding, _PRIOR_DATA)
        cls.env = golden_analysis_support.GoldenFixtureEnvironment.create(routine=True)
        cls.addClassCleanup(cls.env.close)

    def test_routine_projections(self):
        from tests.reference_assets import LIMIT

        for case in self.env.manifest["cases"]:
            with self.subTest(case=case["id"]):
                expected = golden_analysis_support.load_case_expected(self.env.root, case)
                actual = self.env.run_case(case)
                profile = golden_analysis_support.comparison_profile(self.env.manifest, case)
                kind = case["kind"]
                if kind == "cycles":
                    # The end-of-life metrics and source spans require all 193 cycles.
                    def series(result, length):
                        cell, = result["cell_series"]
                        return dict(x=cell["x"][:length], reference=cell["retention_reference_mah"],
                                    quantities={k: v[:length] for k, v in cell["quantities"].items()})
                    expected, actual = series(expected, LIMIT), series(actual, None)
                elif kind == "dcir":
                    # The first charge and discharge pulses are at 7 and 6.
                    for row in expected["cell_series"]:
                        n = sum(p["cycle"] <= LIMIT for p in row["measurement_meta"])
                        self.assertGreater(n, 0)
                        row["n_measurements"] = n
                        for k in ("measurement_meta", "x_cycle", "x_occurrence", "x_time"):
                            row[k] = row[k][:n]
                        row["quantities"] = {k: v[:n] for k, v in row["quantities"].items()}
                elif kind in ("chargeability", "rate_capability"):
                    key = "matches" if kind == "chargeability" else "points"
                    expected = [p for p in expected[key] if p["cycle"] <= LIMIT]
                    self.assertTrue(expected)
                    actual = actual[key]
                elif kind == "time_capacity":
                    # The approved trace covers cycles 1–3. Only source extent changes.
                    for trace in expected["cell_traces"]:
                        for segment in trace["segments"]:
                            for key in ("cycle_end", "source_cycle_count", "source_cycle_end"):
                                if key in segment:
                                    segment[key] = LIMIT
                compare_values(expected, actual, profile=profile)


class GoldenBuilderResolutionTests(unittest.TestCase):
    def test_rate_analysis_uses_its_own_cell_and_plot(self):
        builder = _load_builder()

        with TemporaryDirectory(prefix="golden-builder-") as tmp:
            db_path = Path(tmp) / "snapshot.db"
            conn = __import__("sqlite3").connect(db_path)
            conn.executescript(
                """
                CREATE TABLE analyses (id INTEGER PRIMARY KEY, title TEXT, spec TEXT);
                CREATE TABLE cells (id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE tests (id INTEGER PRIMARY KEY, cell_id INTEGER);
                CREATE TABLE source_files (
                    id INTEGER PRIMARY KEY, path TEXT, hash TEXT, cycle_count INTEGER
                );
                CREATE TABLE test_files (test_id INTEGER, file_id INTEGER, position INTEGER);
                CREATE TABLE cell_metadata (cell_id INTEGER, key TEXT, value TEXT);
                """
            )
            charge_spec = {
                "selection": {"entries": [{"kind": "cell", "ref_id": 30}]},
                "saved_plots": [
                    {"name": "Chargeability comparison", "computation": {}, "aggregation": {}, "presentation": {}},
                    {"name": "Steps view", "computation": {}, "aggregation": {}, "presentation": {}},
                ],
                "spec_version": 1,
            }
            rate_spec = {
                "selection": {"entries": [{"kind": "cell", "ref_id": 99}]},
                "saved_plots": [
                    {
                        "name": "Rate capability comparison",
                        "computation": {},
                        "aggregation": {},
                        "presentation": {},
                    }
                ],
                "spec_version": 1,
            }
            cycles_spec = {
                "selection": {"entries": [{"kind": "cell", "ref_id": 22}]},
                "saved_plots": [
                    {
                        "name": "Charge capacity (mAh/g) comparison test",
                        "computation": {},
                        "aggregation": {},
                        "presentation": {},
                    },
                    {
                        "name": "Time / capacity comparison",
                        "computation": {},
                        "aggregation": {},
                        "presentation": {},
                    },
                ],
                "spec_version": 1,
            }
            dcir_spec = {
                "selection": {"entries": [{"kind": "cell", "ref_id": 31}]},
                "saved_plots": [
                    {
                        "name": "DCIR comparison 0.7C",
                        "computation": {"dcir": {"series": []}},
                        "aggregation": {},
                        "presentation": {},
                    }
                ],
                "dcir_segments": [],
                "spec_version": 1,
            }
            for analysis_id, title, spec in (
                (9, "Test analysis", cycles_spec),
                (20, "Chargeability test", charge_spec),
                (21, "DCIR test", dcir_spec),
                (22, "Rate capability dedicated", rate_spec),
            ):
                conn.execute(
                    "INSERT INTO analyses(id, title, spec) VALUES (?, ?, ?)",
                    (analysis_id, title, json.dumps(spec)),
                )
            for cell_id, path, digest, cycles in (
                (22, str(Path(tmp) / "cycles.ndax"), "aa", 193),
                (30, str(Path(tmp) / "charge.ndax"), "bb", 37),
                (31, str(Path(tmp) / "dcir.ndax"), "cc", 221),
                (99, str(Path(tmp) / "rate.ndax"), "dd", 40),
            ):
                Path(path).write_bytes(b"x")
                conn.execute("INSERT INTO cells(id, name) VALUES (?, ?)", (cell_id, f"cell-{cell_id}"))
                conn.execute("INSERT INTO tests(id, cell_id) VALUES (?, ?)", (cell_id, cell_id))
                conn.execute(
                    "INSERT INTO source_files(id, path, hash, cycle_count) VALUES (?, ?, ?, ?)",
                    (cell_id, path, digest, cycles),
                )
                conn.execute(
                    "INSERT INTO test_files(test_id, file_id, position) VALUES (?, ?, 0)",
                    (cell_id, cell_id),
                )
            conn.commit()

            cases = builder.build_case_definitions(
                conn,
                cycles_analysis_id=9,
                dcir_analysis_id=21,
                chargeability_analysis_id=20,
                rate_analysis_id=22,
                cycles_cell_id=22,
                dcir_cell_id=31,
                chargeability_cell_id=30,
                rate_cell_id=99,
                rate_fixture_cell_id=104,
                plot_names=builder.DEFAULT_PLOT_NAMES,
            )
            rate_case = next(case for case in cases if case["id"] == "rate_capability_baseline")
            self.assertEqual(rate_case["analysis_id"], 22)
            self.assertEqual(rate_case["cell_id"], 99)
            self.assertEqual(rate_case["fixture_cell_id"], 104)
            self.assertEqual(rate_case["plot_name"], "Rate capability comparison")
            self.assertEqual(builder.primary_cell_id(conn, 22), 99)
            self.assertEqual(builder.cell_source_path(conn, 99), Path(tmp) / "rate.ndax")
            conn.close()

    def test_missing_plot_name_fails_clearly(self):
        builder = _load_builder()
        with self.assertRaises(SystemExit) as ctx:
            builder.saved_plot_by_name({"saved_plots": [{"name": "Other"}]}, "Missing plot")
        self.assertIn("Missing plot", str(ctx.exception))


class GoldenDataRootRestoreTests(unittest.TestCase):
    def test_cache_module_uses_restored_root_after_isolation(self):
        saved = os.environ.get("CELLXPLORER_DATA")
        temp = Path(tempfile.mkdtemp(prefix="golden-restore-"))
        try:
            golden_analysis_support.bind_isolated_data_root(temp)
            from app import config
            from app.services import analysis_cache

            self.assertEqual(config.APP_DATA_DIR.resolve(), temp.resolve())
            self.assertEqual(analysis_cache._THUMBNAIL_INDEXES, config.CACHE_DIR / "analysis" / "thumbnail-index")

            golden_analysis_support.restore_data_root_binding(saved)

            from app import config as config_after
            from app.services import cache as cache_mod

            expected = golden_analysis_support.resolved_data_root_from_env(saved)
            self.assertEqual(config_after.APP_DATA_DIR.resolve(), expected)
            self.assertEqual(cache_mod.CACHE_DIR.parent.resolve(), expected)
            self.assertEqual(analysis_cache._THUMBNAIL_INDEXES, cache_mod.CACHE_DIR / "analysis" / "thumbnail-index")
            self.assertFalse(str(cache_mod.CACHE_DIR).startswith(str(temp)))
        finally:
            remove_tree(temp, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(saved)


class GoldenBuilderSafetyTests(unittest.TestCase):
    def setUp(self):
        self.builder = _load_builder()
        self.fixture = self.builder.FIXTURE

    def test_rejects_exact_committed_fixture_root(self):
        with self.assertRaises(SystemExit):
            self.builder.validate_candidate_output_path_or_exit(self.fixture)

    def test_rejects_descendant_of_committed_fixture(self):
        with self.assertRaises(SystemExit):
            self.builder.validate_candidate_output_path_or_exit(self.fixture / "nested-candidate")

    def test_rejects_output_inside_source_tree(self):
        with TemporaryDirectory(prefix="golden-builder-source-") as tmp:
            source = Path(tmp) / "source"
            shutil.copytree(self.fixture, source, ignore=shutil.ignore_patterns("_data", "__pycache__"))
            bad_output = source / "nested" / "candidate"
            with self.assertRaises(SystemExit):
                self.builder.refresh_expected(source, bad_output, replace=True)

    def test_refresh_expected_cleans_data_cache(self):
        with TemporaryDirectory(prefix="golden-builder-refresh-") as tmp:
            source = Path(tmp) / "source"
            output = Path(tmp) / "output"
            shutil.copytree(self.fixture, source, ignore=shutil.ignore_patterns("_data", "__pycache__"))
            self.builder.refresh_expected(source, output, replace=True)
            self.assertFalse((output / "_data").exists())

    def test_scientific_diff_reports_numeric_changes(self):
        from golden_analysis_support import collect_json_diffs

        diffs = collect_json_diffs({"value": 1.0}, {"value": 1.1})
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0]["kind"], "numeric_changed")
        self.assertAlmostEqual(diffs[0]["abs_diff"], 0.1)


if __name__ == "__main__":
    unittest.main()
