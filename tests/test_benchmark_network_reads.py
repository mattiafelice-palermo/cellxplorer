"""Spec 130 A1: the network-read benchmark is read-only, private and disposable."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services.filesystem_cleanup import TemporaryDirectory

REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY / "scripts" / "benchmark_network_reads.py"
GOLDEN = REPOSITORY / "tests" / "fixtures" / "golden_analysis" / "sources"


def write_source(path: Path, index: int) -> Path:
    """A tiny valid recording (Spec 134 Part D); the tests check counts and privacy, not data."""
    from tests import synthetic_neware

    return synthetic_neware.write_ndax(path, synthetic_neware.Plan(cycles=2 + index, points=6 + index))


def run_script(*args: str, timeout: float = 240) -> subprocess.CompletedProcess:
    environment = dict(os.environ)
    environment.pop("CELLXPLORER_DATA", None)
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=REPOSITORY, env=environment,
                          capture_output=True, text=True, timeout=timeout)


def snapshot(folder: Path) -> dict:
    return {str(path.relative_to(folder)): (path.stat().st_size, path.stat().st_mtime_ns)
            for path in folder.rglob("*")}


class BenchmarkNetworkReadsTests(unittest.TestCase):
    def test_all_modes_report_counts_and_timings_only_and_leave_the_folder_alone(self):
        from tests.test_neware_excel import _write_metadata_workbook

        with TemporaryDirectory() as directory:
            folder = Path(directory) / "Private Folder Name"
            (folder / "sub").mkdir(parents=True)
            for index in range(3):
                write_source(folder / f"secret_cell_{index}.ndax", index)
            _write_metadata_workbook(folder / "sub" / "secret_book.xlsx")
            (folder / "notes.txt").write_text("ignored", encoding="utf-8")
            before = snapshot(folder)
            report_path = Path(directory) / "report.json"
            completed = run_script(str(folder), "--modes", "ceiling,inspection,ndax-headers,workbooks",
                                   "--threads", "1,2", "--chunks-mib", "1", "--treat-as-network",
                                   "--json", str(report_path))
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(snapshot(folder), before)
            text = report_path.read_text(encoding="utf-8")
            for private in ("secret", "Private", "golden", directory):
                self.assertNotIn(private, text)
                self.assertNotIn(private, completed.stdout)
            report = json.loads(text)
            self.assertEqual(report["corpus"]["files"], 4)
            self.assertEqual(report["corpus"]["by_suffix"], {".ndax": 3, ".xlsx": 1})
            ceiling = report["modes"]["ceiling"]["result"]
            self.assertEqual([(row["threads"], row["chunk_mib"]) for row in ceiling], [(1, 1), (2, 1)])
            self.assertTrue(all(row["bytes"] == report["corpus"]["bytes"] for row in ceiling))
            inspection = report["modes"]["inspection"]["result"]
            self.assertEqual((inspection["files"], inspection["failures"]), (4, 0))
            self.assertEqual(inspection["per_file"]["copy_and_hash"]["count"], 4)
            self.assertEqual(inspection["per_file"]["header_from_copy"]["count"], 4)
            self.assertIsNotNone(inspection["sample_s"])
            headers = report["modes"]["ndax-headers"]["result"]
            self.assertEqual((headers["files"], headers["result_mismatches"], headers["errors"]), (3, 0, 0))
            # These files are smaller than the tail read, so one request holds the
            # header; test_range_reads proves two on every real-size golden file.
            self.assertEqual(headers["read_requests_after"]["median_s"], 1)
            workbooks = report["modes"]["workbooks"]["result"]
            self.assertEqual((workbooks["files"], workbooks["result_mismatches"], workbooks["errors"]), (1, 0, 0))

    def test_spec_132_1_copy_and_phase_modes_are_private_and_read_only(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "Private Folder Name"
            folder.mkdir()
            for index in range(3):
                write_source(folder / f"secret_cell_{index}.ndax", index)
            before = snapshot(folder)
            report_path = Path(directory) / "report.json"
            completed = run_script(
                str(folder), "--modes", "copy-variants,copy-matrix,phase-reads", "--rounds", "1",
                "--copy-threads", "2", "--matrix", "path-stats:2,lean-info:2,lean-info-exact:2,win-minimal:2",
                "--no-size-pass", "--max-file-bytes", str(10**9), "--json", str(report_path),
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(snapshot(folder), before)
            text = report_path.read_text(encoding="utf-8")
            for private in ("secret", "Private", "golden", directory):
                self.assertNotIn(private, text)
                self.assertNotIn(private, completed.stdout)
            report = json.loads(text)
            variants = report["modes"]["copy-variants"]["result"]["rounds"][0]
            self.assertEqual(variants["errors"], 0)
            self.assertTrue(all(entry["handle_vs_path_stat_mismatches"] == 0
                                for entry in variants["variants"].values()))
            runs = report["modes"]["copy-matrix"]["result"]["runs"]
            self.assertEqual(len(runs), 4)
            self.assertTrue(all(not run["errors"] and run["changed_during_read"] == 0 for run in runs))
            phases = report["modes"]["phase-reads"]["result"]
            self.assertEqual({name: phases[name]["errors"] for name in phases},
                             {"header_hint": 0, "quick_voltage_preview": 0})

    def test_failing_sources_are_counted_and_never_named_on_any_stream(self):
        import zipfile

        from tests.test_neware_excel import _write_metadata_workbook

        with TemporaryDirectory() as directory:
            folder = Path(directory) / "Private Folder Name"
            folder.mkdir()
            data = write_source(folder / "secret_good.ndax", 0).read_bytes()
            (folder / "secret_truncated.ndax").write_bytes(data[: len(data) // 2])
            # A workbook that is recognised but whose metadata read fails logs
            # a warning naming the file.
            good_book = Path(directory) / "good.xlsx"
            _write_metadata_workbook(good_book)
            with zipfile.ZipFile(good_book) as source, \
                    zipfile.ZipFile(folder / "secret_badstyles.xlsx", "w", zipfile.ZIP_DEFLATED) as target:
                for info in source.infolist():
                    payload = source.read(info.filename)
                    target.writestr(info, b"<styleSheet><<<broken" if info.filename == "xl/styles.xml" else payload)
            before = snapshot(folder)
            report_path = Path(directory) / "report.json"
            completed = run_script(str(folder), "--modes", "inspection,ndax-headers,workbooks,file-costs",
                                   "--treat-as-network", "--json", str(report_path))
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(snapshot(folder), before)
            streams = completed.stdout + completed.stderr + report_path.read_text(encoding="utf-8")
            for private in ("secret", "Private", directory):
                self.assertNotIn(private, streams)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertGreaterEqual(report["modes"]["inspection"]["result"]["failures"], 1)
            headers = report["modes"]["ndax-headers"]["result"]
            self.assertEqual((headers["errors"], headers["read_request_errors"]), (2, 1))
            costs = report["modes"]["file-costs"]["result"]
            self.assertEqual((costs["files"], costs["errors"]), (3, 0))
            self.assertEqual(costs["per_file"]["first_open"]["count"], 3)

    def test_refuses_to_write_the_report_into_a_source_folder(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "src"
            folder.mkdir()
            write_source(folder / "c.ndax", 0)
            before = snapshot(folder)
            completed = run_script(str(folder), "--modes", "file-costs", "--json", str(folder / "report.json"))
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("Refusing to write the report into a source folder", completed.stderr)
            self.assertEqual(snapshot(folder), before)

    def test_select_splits_the_folder(self):
        # The split itself, in-process: the script's listing functions are plain code.
        import importlib.util

        spec = importlib.util.spec_from_file_location("benchmark_network_reads_under_test", SCRIPT)
        benchmark = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(benchmark)
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "src"
            (folder / "inner").mkdir(parents=True)
            for index in range(4):
                write_source((folder / "inner" if index == 3 else folder) / f"c{index}.ndax", index)
            (folder / "notes.txt").write_text("not a source", encoding="utf-8")
            listed = sorted(folder.rglob("*.ndax"), key=lambda path: str(path).casefold())
            self.assertEqual(benchmark.corpus(folder, "all", None), listed)
            self.assertEqual(benchmark.corpus(folder, "even", None), listed[0::2])
            self.assertEqual(benchmark.corpus(folder, "odd", None), listed[1::2])
            self.assertEqual(benchmark.corpus(folder, "all", 3), listed[:3])
            listing = Path(directory) / "sources.txt"
            lines = [str(path) for path in listed[:3]] + ["notes.txt"]
            listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertEqual(benchmark.listed_corpus(listing, "even", None), [listed[0], listed[2]])
            # End to end once: the flags reach the corpus, and a folder with a listing is refused.
            report_path = Path(directory) / "listed.json"
            completed = run_script("--paths-file", str(listing), "--modes", "ndax-headers", "--select", "odd",
                                   "--rounds", "1", "--json", str(report_path))
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(report_path.read_text(encoding="utf-8"))["corpus"]["files"], 1)
            self.assertNotEqual(run_script(str(folder), "--paths-file", str(listing)).returncode, 0)

    def test_a_failure_never_prints_a_path(self):
        with TemporaryDirectory() as directory:
            listing = Path(directory) / "sources.txt"
            missing = Path(directory) / "secret_missing_cell.ndax"
            listing.write_text(f"{missing}\n", encoding="utf-8")
            completed = run_script("--paths-file", str(listing), "--modes", "ceiling")
            self.assertEqual(completed.returncode, 2)
            self.assertIn("Benchmark stopped: FileNotFoundError", completed.stderr)
            self.assertNotIn("secret", completed.stderr + completed.stdout)

    def test_refuses_a_real_data_root(self):
        real = Path.home() / ".cellxplorer" / "never-created"
        completed = run_script(str(real), "--modes", "ceiling")
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("Refusing", completed.stderr)
        self.assertFalse(real.exists())
        report = Path.home() / ".cellxplorer-beta" / "never-created" / "report.json"
        completed = run_script(str(REPOSITORY / "tests" / "fixtures" / "golden_analysis" / "sources"),
                               "--modes", "file-costs", "--json", str(report))
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("Refusing to use a real CellXplorer data root as the report location", completed.stderr)
        self.assertFalse(report.exists())
        environment_check = subprocess.run(
            [sys.executable, str(SCRIPT), str(REPOSITORY / "tests"), "--modes", "ceiling"],
            cwd=REPOSITORY, capture_output=True, text=True, timeout=60,
            env={**os.environ, "CELLXPLORER_DATA": str(Path.home() / ".cellxplorer-beta")})
        self.assertNotEqual(environment_check.returncode, 0)
        self.assertIn("Refusing", environment_check.stderr)


if __name__ == "__main__":
    unittest.main()
