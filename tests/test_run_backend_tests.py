"""The shared test runner: task order, workers, timing reports and the time budget (Spec 134)."""

from backend.app.services.filesystem_cleanup import TemporaryDirectory
import importlib.util
import io
import json
import shutil
import os
import subprocess
import sys
import threading
import types
import unittest
from types import SimpleNamespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = load_script("run_backend_tests")
worker = load_script("test_worker")
worker_state = load_script("test_worker_state")


def make_runner_repo(root: Path, *, isolated: str = "") -> None:
    (root / "tests").mkdir()
    (root / "frontend" / "tests").mkdir(parents=True)
    (root / "tests" / "test_alpha.py").write_text(isolated, encoding="utf-8")
    (root / "tests" / "test_beta.py").write_text("", encoding="utf-8")
    for name in ("a.test.ts", "b.test.ts"):
        (root / "frontend" / "tests" / name).write_text("", encoding="utf-8")


def module_report(module: str, tests=(), *, ok=True, import_s=0.01, run_s=0.02) -> dict:
    return {
        "module": module,
        "ok": ok,
        "tests_run": len(tests),
        "import_s": import_s,
        "run_s": run_s,
        "fixture_s": 0.0,
        "tests": [list(item) for item in tests],
        "class_fixtures": {},
    }


class FakeWorker:
    """Stands in for a ``test_worker.py --serve`` process."""

    started: list[int] = []
    ran: list[tuple[int, str]] = []
    failing: set[str] = set()

    def __init__(self, options, index):
        self.options = options
        self.index = index
        self.ready = True
        FakeWorker.started.append(index)

    def run(self, module):
        FakeWorker.ran.append((self.index, module))
        ok = module not in FakeWorker.failing
        detail = "" if ok else "module failure detail"
        return (0 if ok else 1), detail, module_report(module, [(f"{module}.T.test", 0.001, "ok")], ok=ok)

    def close(self):
        pass


def fake_frontend(*, node_executable, root, files, results_path):
    """Stands in for one shared Node process: writes the reporter's JSON lines."""
    FRONTEND_SHARDS.append([path.name for path in files])
    results_path.parent.mkdir(parents=True, exist_ok=True)
    lines, failed = [], False
    for path in files:
        failing = path.name == "b.test.ts" and FAIL_FRONTEND
        failed |= failing
        item = {"file": str(path), "name": "works", "nesting": 0, "ms": 5.0, "outcome": "fail" if failing else "ok"}
        if failing:
            item["error"] = "frontend failure detail"
        lines.append(json.dumps(item))
    results_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return (1 if failed else 0), "spec reporter output", 0.01


FRONTEND_SHARDS: list[list[str]] = []


FAIL_FRONTEND = False


class RunnerMainTests(unittest.TestCase):
    def setUp(self):
        FakeWorker.started = []
        FakeWorker.ran = []
        FRONTEND_SHARDS.clear()
        FakeWorker.failing = set()
        global FAIL_FRONTEND
        FAIL_FRONTEND = False
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_main(self, argv, *, isolated=""):
        if not (self.root / "tests").exists():
            make_runner_repo(self.root, isolated=isolated)
        isolated_calls: list[dict] = []

        def fake_isolated(**kwargs):
            isolated_calls.append(kwargs)
            report = runner.module_report_path(kwargs["data_dir"])
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps(module_report(kwargs["module"])), encoding="utf-8")
            return kwargs["module"], 0, "", str(kwargs["data_dir"]), 0.01

        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(runner, "repo_root", return_value=self.root),
            mock.patch.object(runner, "ModuleWorker", FakeWorker),
            mock.patch.object(runner, "run_frontend_shard", side_effect=fake_frontend),
            mock.patch.object(runner, "run_module_timed", side_effect=fake_isolated),
            # Its own lock file: a real preflight elsewhere on the machine must not block this.
            mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "CELLXPLORER_PREFLIGHT_LOCK_PATH": str(self.root / "lock")}),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = runner.main(
                [
                    "--node",
                    "node.exe",
                    "--data-root",
                    str(self.root / "data"),
                    "--report",
                    str(self.root / "report.json"),
                    *argv,
                ]
            )
        return code, stdout.getvalue(), stderr.getvalue(), isolated_calls

    def test_backend_modules_share_workers_and_frontend_files_share_the_pool(self):
        code, out, _err, isolated = self.run_main(["--jobs", "2", "--isolation", "worker"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(module for _index, module in FakeWorker.ran), ["tests.test_alpha", "tests.test_beta"])
        self.assertLessEqual(len(FakeWorker.started), 2)
        self.assertEqual(isolated, [])
        self.assertIn("PASS frontend/tests/a.test.ts", out)
        self.assertIn("All 4 backend/frontend test files/modules passed.", out)
        self.assertIn("Slowest tests:", out)
        report = json.loads((self.root / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [item["name"] for item in report["modules"]],
            ["frontend/tests/a.test.ts", "frontend/tests/b.test.ts", "tests.test_alpha", "tests.test_beta"],
        )

    def test_private_reference_uses_reserved_slots_even_on_failure(self):
        make_runner_repo(self.root)
        (self.root / "data/maccor-audit").mkdir(parents=True)
        (self.root / "tests/test_time_capacity_reference.py").touch()
        for i in range(8):
            (self.root / f"tests/test_more_{i}.py").touch()
        FakeWorker.failing.add(runner.REFERENCE_MODULE)
        with mock.patch.dict(os.environ, CELLXPLORER_PREFLIGHT_CPU_BUDGET="8", CELLXPLORER_REFERENCE_REPORT=""):
            code, *_ = self.run_main(["--jobs", "8"])
        self.assertEqual(code, 1)
        report = json.loads((self.root / "report.json").read_text())
        reserved, = [e for e in report["timeline"] if e["kind"] == "reserved"]
        task, = [e for e in report["timeline"] if e["kind"] == "backend" and e["name"] == runner.REFERENCE_MODULE]
        self.assertNotEqual(reserved["slot"], task["slot"])
        self.assertGreaterEqual(reserved["end_s"], task["end_s"])
        self.assertEqual(len(report["modules"]), 13)

    def test_child_heavy_modules_stay_on_bounded_slots(self):
        make_runner_repo(self.root)
        names = sorted(runner.CHILD_HEAVY)
        for module in names:
            (self.root / "tests" / (module.split(".")[-1] + ".py")).touch()
        with mock.patch.dict(os.environ, CELLXPLORER_PREFLIGHT_CPU_BUDGET="6"):
            code, *_ = self.run_main(["--jobs", "6"])
        self.assertEqual(code, 0)
        heavy = [(index, module) for index, module in FakeWorker.ran if module in names]
        self.assertCountEqual([name for _, name in heavy], names)
        self.assertLessEqual({slot for slot, _ in heavy}, {4, 5})
        self.assertEqual(runner.test_environment(6)["OMP_NUM_THREADS"], "1")

    def test_workers_are_the_default(self):
        code, _out, _err, isolated = self.run_main(["--jobs", "2"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(module for _index, module in FakeWorker.ran), ["tests.test_alpha", "tests.test_beta"])
        self.assertEqual(isolated, [])
        report = json.loads((self.root / "report.json").read_text(encoding="utf-8"))
        workers = {item["name"]: item.get("worker") for item in report["modules"] if item["kind"] == "backend"}
        self.assertTrue(all(isinstance(value, dict) and "slot" in value for value in workers.values()), workers)

    def test_cold_queue_puts_long_modules_ahead_and_drains_restricted_work(self):
        make_runner_repo(self.root)
        heavy = sorted(runner.CHILD_HEAVY)[0]
        (self.root / "tests" / (heavy.split(".")[-1] + ".py")).touch()
        (self.root / "tests/test_time_capacity_reference.py").touch()
        (self.root / "tests/test_private_mb_release.py").touch()
        (self.root / runner.BUDGET_FILE).write_text(json.dumps({"modules": {
            "tests.test_beta": {"ms": 14000, "reason": "large fixture"},
            runner.REFERENCE_MODULE: {"ms": 1000, "reason": "reference"},
        }}), encoding="utf-8")
        with mock.patch.dict(os.environ, CELLXPLORER_PRIVATE_CORPUS=str(self.root)):
            code, out, *_ = self.run_main(["--jobs", "1", "--skip-frontend-tests"])
        self.assertEqual(code, 0)
        self.assertEqual([name for _, name in FakeWorker.ran],
                         [runner.REFERENCE_MODULE, heavy, "tests.test_beta",
                          runner.PRIVATE_MB_MODULE, "tests.test_alpha"])
        self.assertIn("Idle time at pool end per worker", out)

    def test_timeline_counts_one_node_process_and_includes_worker_lifetime(self):
        code, out, _, _ = self.run_main(["--jobs", "1"])
        self.assertEqual(code, 0)
        self.assertIn("Last task:", out)
        report = json.loads((self.root / "report.json").read_text())
        events = report["timeline"]
        self.assertEqual([e["kind"] for e in events], ["start", "backend", "backend", "frontend", "close"])
        self.assertTrue(all(e["start_s"] <= e["end_s"] for e in events))
        self.assertEqual(events[3]["process_s"], 0.01)
        self.assertEqual(len(events[3]["files"]), 2)
        self.assertEqual(len(report["idle_tail_s"]), 1)

    def test_history_survives_targeted_failed_coverage_and_isolated_runs(self):
        args = ["--jobs", "1"]
        self.assertEqual(self.run_main(args)[0], 0)
        path = runner.history_path(self.root, self.root / "report.json", 1)
        before = path.read_bytes()
        self.assertEqual(self.run_main(args + ["test_alpha"])[0], 0)
        self.assertEqual(self.run_main(args + ["--isolation", "process"])[0], 0)
        with mock.patch.object(runner, "write_coverage_summary") as summary:
            self.assertEqual(self.run_main(args + ["--coverage", str(self.root / "cov.json")])[0], 0)
            self.assertTrue(summary.call_args.kwargs["whole_suite"])
        FakeWorker.failing = {"tests.test_alpha"}
        self.assertEqual(self.run_main(args)[0], 1)
        self.assertEqual(path.read_bytes(), before)
        FakeWorker.failing.clear()
        self.assertEqual(self.run_main(args + ["--skip-frontend-tests"])[0], 0)
        samples = runner.read_history(path)
        self.assertEqual(len(samples["frontend/tests/a.test.ts"]), 1)
        self.assertEqual(len(samples["tests.test_beta"]), 2)

    def test_median_history_is_bounded_and_separates_profiles(self):
        path = runner.history_path(self.root, self.root / "report.json", 1)
        history = {"tests.test_alpha": [2, 2, 2, 2, 900], "tests.test_beta": [3, 3, 3]}
        runner.write_json(path, {"version": 1, "samples": history})
        code, _, _, _ = self.run_main(["--jobs", "1", "--skip-frontend-tests"])
        self.assertEqual(code, 0)
        self.assertEqual(FakeWorker.ran[0][1], "tests.test_beta")
        self.assertEqual(len(runner.read_history(path)["tests.test_alpha"]), 5)
        self.assertNotEqual(path, runner.history_path(self.root, self.root / "report.json", 2))
        (self.root / "data/maccor-audit").mkdir()
        self.assertNotEqual(path, runner.history_path(self.root, self.root / "report.json", 1))

    def test_corrupt_history_still_schedules_everything_and_starts_reference_early(self):
        make_runner_repo(self.root)
        (self.root / "tests/test_time_capacity_reference.py").touch()
        path = runner.history_path(self.root, self.root / "report.json", 1)
        path.write_text("invalid")
        code, _, _, _ = self.run_main(["--jobs", "1"])
        self.assertEqual(code, 0)
        self.assertEqual(FakeWorker.ran[0][1], "tests.test_time_capacity_reference")
        self.assertEqual(len(runner.read_history(path)), 5)

    def test_slot_exception_fails_and_cannot_promote_a_coverage_map(self):
        with mock.patch.object(FakeWorker, "run", side_effect=ValueError("broken worker")), \
                mock.patch.object(runner, "write_coverage_summary") as summary:
            code, out, err, _ = self.run_main(["--jobs", "1", "--coverage", str(self.root / "cov.json")])
        self.assertEqual(code, 1)
        self.assertIn("broken worker", err)
        self.assertIn("tests.test_alpha", err)
        self.assertNotIn("modules passed", out)
        summary.assert_not_called()

    def test_dropped_or_duplicate_shard_results_fail_closed(self):
        original = runner.frontend_shard_results
        for count in (0, 2):
            def faulty(*args):
                return original(*args)[:1] * count
            with mock.patch.object(runner, "frontend_shard_results", side_effect=faulty):
                code, _, err, _ = self.run_main(["--jobs", "1"])
            self.assertEqual(code, 1)
            self.assertIn("missing results", err)
            self.assertIn("b.test.ts", err)
            self.assertFalse(list(self.root.glob("*.history-*.json")))

    def test_bad_report_identity_or_close_failure_cannot_pass(self):
        wrong = module_report("tests.test_other", [("test_other", 0.1, "ok")])
        with mock.patch.object(FakeWorker, "run", return_value=(0, "", wrong)):
            code, _, err, _ = self.run_main(["--jobs", "1"])
        self.assertEqual(code, 1)
        self.assertIn("mismatched report", err)
        with mock.patch.object(FakeWorker, "close", side_effect=OSError("close failed")):
            code, _, err, _ = self.run_main(["--jobs", "1"])
        self.assertEqual(code, 1)
        self.assertIn("close failed", err)
        self.assertFalse(list(self.root.glob("*.history-*.json")))

    def test_isolated_modules_get_their_own_process(self):
        code, _out, _err, isolated = self.run_main(["--jobs", "1", "--isolation", "worker"], isolated="ISOLATED_PROCESS = True\n")
        self.assertEqual(code, 0)
        self.assertEqual([call["module"] for call in isolated], ["tests.test_alpha"])
        self.assertEqual([module for _index, module in FakeWorker.ran], ["tests.test_beta"])

    def test_process_per_module_runs_every_backend_module_alone(self):
        code, _out, _err, isolated = self.run_main(["--jobs", "2", "--process-per-module"])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(call["module"] for call in isolated), ["tests.test_alpha", "tests.test_beta"])
        self.assertEqual(FakeWorker.ran, [])

    def test_each_module_gets_its_own_data_folder(self):
        code, _out, _err, isolated = self.run_main(["--jobs", "2", "--process-per-module"])
        self.assertEqual(code, 0)
        folders = {str(call["data_dir"]) for call in isolated}
        self.assertEqual(len(folders), 2)

    def test_named_modules_run_alone(self):
        code, out, _err, _isolated = self.run_main(["--isolation", "worker", "tests/test_beta.py"])
        self.assertEqual(code, 0)
        self.assertEqual([module for _index, module in FakeWorker.ran], ["tests.test_beta"])
        self.assertIn("All 1 backend test modules passed.", out)

    def test_unknown_module_is_refused(self):
        code, _out, err, _isolated = self.run_main(["tests.test_missing"])
        self.assertEqual(code, 1)
        self.assertIn("Unknown test modules: tests.test_missing", err)

    def test_failures_name_the_exact_module_and_file(self):
        global FAIL_FRONTEND
        FAIL_FRONTEND = True
        FakeWorker.failing = {"tests.test_beta"}
        code, _out, err, _isolated = self.run_main(["--jobs", "3", "--isolation", "worker"])
        self.assertEqual(code, 1)
        self.assertIn("=== frontend/tests/b.test.ts ===", err)
        self.assertIn("frontend failure detail", err)
        self.assertIn("=== tests.test_beta ===", err)
        self.assertIn("module failure detail", err)

    def test_skip_frontend_tests_keeps_backend_modules(self):
        code, out, _err, _isolated = self.run_main(["--jobs", "2", "--isolation", "worker", "--skip-frontend-tests"])
        self.assertEqual(code, 0)
        self.assertIn(runner.FRONTEND_POLICY_SKIP_MESSAGE, out)
        self.assertIn("All 2 backend test modules passed.", out)

    def test_last_report_orders_the_longest_module_first(self):
        (self.root / "report.json").write_text(
            json.dumps({"modules": [{"name": "tests.test_beta", "duration_s": 9.0}]}), encoding="utf-8"
        )
        code, _out, _err, _isolated = self.run_main(["--jobs", "1", "--isolation", "worker", "--skip-frontend-tests"])
        self.assertEqual(code, 0)
        self.assertEqual([module for _index, module in FakeWorker.ran], ["tests.test_beta", "tests.test_alpha"])


    def test_frontend_files_share_node_processes_and_keep_per_file_results(self):
        code, out, _err, _isolated = self.run_main(["--jobs", "2", "--isolation", "worker"])
        self.assertEqual(code, 0)
        self.assertEqual(FRONTEND_SHARDS, [["a.test.ts", "b.test.ts"]])
        self.assertIn("(1 Node processes)", out)
        self.assertIn("PASS frontend/tests/b.test.ts", out)
        report = json.loads((self.root / "report.json").read_text(encoding="utf-8"))
        tests = {item["name"]: item["report"]["tests"] for item in report["modules"]}
        self.assertEqual(tests["frontend/tests/a.test.ts"], [["frontend/tests/a.test.ts::works", 0.005, "ok"]])

    def test_nested_describe_tests_keep_their_outcomes_and_time(self):
        make_runner_repo(self.root)
        files = sorted((self.root / "frontend" / "tests").glob("*.test.ts"))
        results_path = self.root / "nested.jsonl"
        results_path.write_text("\n".join(
            json.dumps(dict(file=str(path), name="nested", nesting=2, ms=7, outcome="ok")) for path in files
        ), encoding="utf-8")
        for result in runner.frontend_shard_results(self.root, files, results_path, 0, "", 1):
            self.assertEqual(result.report["tests"], [[result.name + "::nested", 0.007, "ok"]])
            self.assertEqual(result.duration, 0.007)

    def test_a_marked_frontend_file_gets_its_own_node_process(self):
        make_runner_repo(self.root)
        (self.root / "frontend" / "tests" / "a.test.ts").write_text(
            "// test-isolation: process\n", encoding="utf-8")
        files = sorted((self.root / "frontend" / "tests").glob("*.test.ts"))
        shards = runner.frontend_shards(files, {}, 4, self.root)
        self.assertEqual([[path.name for path in shard] for shard in shards], [["a.test.ts"], ["b.test.ts"]])

    def test_shards_balance_by_last_time(self):
        make_runner_repo(self.root)
        for name in ("c.test.ts", "d.test.ts"):
            (self.root / "frontend" / "tests" / name).write_text("", encoding="utf-8")
        files = sorted((self.root / "frontend" / "tests").glob("*.test.ts"))
        last = {"frontend/tests/a.test.ts": 9.0, "frontend/tests/b.test.ts": 5.0,
                "frontend/tests/c.test.ts": 4.0, "frontend/tests/d.test.ts": 1.0}
        with mock.patch.object(runner, "FRONTEND_FILES_PER_SHARD", 2):
            shards = runner.frontend_shards(files, last, 4, self.root)
        self.assertEqual([[path.name for path in shard] for shard in shards],
                         [["a.test.ts", "d.test.ts"], ["b.test.ts", "c.test.ts"]])

    def test_small_pools_split_long_frontend_batches_without_excess_launches(self):
        files = [self.root / f"{n}.test.ts" for n in range(179)]
        for path in files:
            path.touch()
        for jobs, expected in ((1, 1), (4, 8), (12, 12)):
            with self.subTest(jobs=jobs):
                shards = runner.frontend_shards(files, {}, jobs, self.root)
                self.assertEqual(len(shards), expected)
                self.assertCountEqual([path for shard in shards for path in shard], files)
                self.assertLessEqual(max(map(len, shards)), -(-len(files) // expected))

    def test_a_crashed_shard_fails_its_files_with_the_process_output(self):
        make_runner_repo(self.root)
        files = sorted((self.root / "frontend" / "tests").glob("*.test.ts"))
        results_path = self.root / "r.jsonl"
        results_path.write_text(json.dumps({"file": str(files[0]), "name": "one", "nesting": 0, "ms": 2,
                                            "outcome": "ok"}) + "\n", encoding="utf-8")
        results = runner.frontend_shard_results(self.root, files, results_path, 7, "SyntaxError in b", 1.0)
        # Nothing says which file made Node fail, so neither counts as passed.
        self.assertEqual([(item.name, item.exit_code) for item in results],
                         [("frontend/tests/a.test.ts", 1), ("frontend/tests/b.test.ts", 1)])
        self.assertIn("SyntaxError in b", results[1].output)

    def test_the_shared_process_flag_is_the_spelling_node_22_accepts(self):
        # GitHub's runner uses Node 22, which rejects ``--test-isolation=none``: every
        # frontend file failed there with "bad option" while Node 24 passed locally.
        self.assertEqual(runner.NODE_SHARED_PROCESS_FLAG, "--experimental-test-isolation=none")
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            return subprocess.CompletedProcess(command, 0, "", "")

        with TemporaryDirectory() as temp_dir, mock.patch.object(runner.subprocess, "run", fake_run):
            runner.run_frontend_shard(node_executable="node", root=ROOT, files=[ROOT / "a.test.ts"],
                                      results_path=Path(temp_dir) / "r.jsonl")
        self.assertIn(runner.NODE_SHARED_PROCESS_FLAG, captured["command"])
        self.assertNotIn("--test-isolation=none", captured["command"])

    def test_a_failing_test_is_charged_to_its_own_file(self):
        make_runner_repo(self.root)
        files = sorted((self.root / "frontend" / "tests").glob("*.test.ts"))
        results_path = self.root / "r.jsonl"
        results_path.write_text("\n".join(json.dumps(item) for item in (
            {"file": str(files[0]), "name": "one", "nesting": 0, "ms": 2, "outcome": "ok"},
            {"file": str(files[1]), "name": "two", "nesting": 0, "ms": 2, "outcome": "fail", "error": "no"},
        )) + "\n", encoding="utf-8")
        results = runner.frontend_shard_results(self.root, files, results_path, 1, "", 1.0)
        self.assertEqual([item.exit_code for item in results], [0, 1])

    def test_real_node_failures_outside_a_test_fail_the_shard(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is not installed")
        cases = {
            "exit code set": "test('ok', () => {});\nprocess.exitCode = 1;\n",
            "throws after the tests": "test('ok', () => {});\nsetTimeout(() => { throw new Error('late'); }, 0);\n",
            "describe throws": "describe('d', () => { throw new Error('boom'); });\n",
            "ends the process": "test('ok', () => { process.exit(0); });\n",
        }
        for case, body in cases.items():
            with self.subTest(case=case), TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                (root / "scripts").mkdir()
                shutil.copy(ROOT / runner.NODE_REPORTER, root / runner.NODE_REPORTER)
                tests = root / "frontend" / "tests"
                tests.mkdir(parents=True)
                header = "import { describe, test } from 'node:test';\nimport assert from 'node:assert';\n"
                first = tests / "a.test.mjs"
                first.write_text(header + body, encoding="utf-8")
                second = tests / "b.test.mjs"
                second.write_text(header + "test('fine', () => { assert.ok(true); });\n", encoding="utf-8")
                files = [first, second]
                results_path = root / "r.jsonl"
                code, output, duration = runner.run_frontend_shard(
                    node_executable=node, root=root, files=files, results_path=results_path)
                results = runner.frontend_shard_results(root, files, results_path, code, output, duration)
                self.assertTrue(any(item.exit_code != 0 for item in results), (case, code, output[-500:]))
                self.assertNotEqual(results[0].exit_code, 0, case)


class RunnerHelperTests(unittest.TestCase):
    def test_run_module_gives_the_worker_its_data_folder_and_report(self):
        observed = {}

        def fake_run(command, cwd, env, capture_output, text, shell):
            observed["command"] = command
            observed["env"] = env
            return mock.Mock(returncode=0, stdout="", stderr="")

        with TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "data" / "tests-test_alpha"
            with mock.patch.object(runner.subprocess, "run", side_effect=fake_run):
                result = runner.run_module(
                    python_executable=sys.executable,
                    root=ROOT,
                    module="tests.test_alpha",
                    data_dir=data_dir,
                    backend_jobs=2,
                )
        self.assertEqual(result[3], str(data_dir))
        self.assertEqual(observed["env"]["CELLXPLORER_DATA"], str(data_dir))
        self.assertIn("--module", observed["command"])
        self.assertEqual(
            observed["command"][observed["command"].index("--report") + 1],
            str(runner.module_report_path(data_dir)),
        )

    def test_split_selection_accepts_names_paths_and_frontend_files(self):
        backend, frontend = runner.split_selection(
            ROOT, ["tests.test_a", "tests\\test_b.py", "test_c", "frontend/tests/x.test.ts"]
        )
        self.assertEqual(backend, ["tests.test_a", "tests.test_b", "tests.test_c"])
        self.assertEqual(frontend, [ROOT / "frontend" / "tests" / "x.test.ts"])

    def test_isolated_marker_must_be_a_whole_line(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "tests").mkdir()
            (root / "tests" / "test_a.py").write_text("ISOLATED_PROCESS = True\n", encoding="utf-8")
            (root / "tests" / "test_b.py").write_text("# ISOLATED_PROCESS = True is not set\n", encoding="utf-8")
            self.assertEqual(runner.isolated_modules(root, ["tests.test_a", "tests.test_b"]), {"tests.test_a"})

    def test_ndax_budget_reduces_when_test_parallelism_is_high(self):
        with mock.patch.dict(os.environ, {"CELLXPLORER_PREFLIGHT_CPU_BUDGET": "8"}, clear=False):
            self.assertLess(runner.ndax_worker_budget(8), runner.ndax_worker_budget(1))

    def test_jobs_respect_the_cpu_budget_and_the_sixteen_cap(self):
        with mock.patch.dict(os.environ, {"CELLXPLORER_PREFLIGHT_CPU_BUDGET": "4"}, clear=False):
            self.assertEqual(runner.effective_backend_jobs(16, 20), 4)
        with mock.patch.dict(os.environ, {"CELLXPLORER_PREFLIGHT_CPU_BUDGET": "32"}, clear=False):
            self.assertEqual(runner.default_jobs(), 16)

class TimeBudgetTests(unittest.TestCase):
    def write_budget(self, root: Path, payload: dict) -> None:
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests" / "test_time_budget.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_entries_need_a_reason(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.write_budget(root, {"tests": {"tests.test_a.T.test_x": {"ms": 500}}})
            with self.assertRaisesRegex(ValueError, "needs a reason"):
                runner.load_budget(root)

    def test_most_specific_entry_wins(self):
        budget = runner.Budget(
            test_ms=100,
            module_ms=2000,
            tests={"tests.test_a": 300.0, "tests.test_a.T.test_slow": 900.0},
            modules={},
        )
        self.assertEqual(budget.for_test("tests.test_a.T.test_slow"), 900.0)
        self.assertEqual(budget.for_test("tests.test_a.T.test_other"), 300.0)
        self.assertEqual(budget.for_test("tests.test_b.T.test"), 100.0)

    def test_a_frontend_file_entry_covers_its_tests(self):
        budget = runner.Budget(
            test_ms=100,
            module_ms=2000,
            tests={"frontend/tests/a.test.ts": 700.0, "frontend/tests/a.test.ts::slow one": 1500.0},
            modules={},
        )
        self.assertEqual(budget.for_test("frontend/tests/a.test.ts::slow one"), 1500.0)
        self.assertEqual(budget.for_test("frontend/tests/a.test.ts::renders a.b.c"), 700.0)
        self.assertEqual(budget.for_test("frontend/tests/b.test.ts::other"), 100.0)

    def test_only_ten_times_over_fails_and_only_when_enforced(self):
        budget = runner.Budget(test_ms=100, module_ms=2000, tests={}, modules={})
        result = runner.TaskResult(
            "tests.test_a",
            "backend",
            0,
            "",
            1.0,
            report=module_report(
                "tests.test_a",
                [("tests.test_a.T.fast", 0.05, "ok"), ("tests.test_a.T.slow", 0.5, "ok"), ("tests.test_a.T.huge", 1.5, "ok"), ("tests.test_a.T.skipped", 9, "skip")],
                import_s=0.5,
                run_s=2.0,
            ),
        )
        findings = runner.check_budget([result], budget)
        self.assertEqual([item.name for item in findings], ["tests.test_a.T.huge", "tests.test_a.T.slow", "tests.test_a"])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(runner.report_budget(findings, enforce=False), 0)
            self.assertEqual(runner.report_budget(findings, enforce=True), 1)
            self.assertEqual(runner.report_budget(findings[1:], enforce=True), 0)

    def test_ci_reports_severe_module_overruns_without_failing(self):
        budget = runner.Budget(test_ms=100, module_ms=2000, tests={}, modules={})
        report = module_report("tests.test_a", [("tests.test_a.T.fast", .02, "ok")],
                               import_s=2, run_s=28)
        result = runner.TaskResult("tests.test_a", "backend", 0, "", 30, report=report)
        findings = runner.check_budget([result], budget)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].factor, 15)
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.report_budget(findings, enforce=True), 0)
        self.assertIn("tests.test_a [module warning]", output.getvalue())

    def test_the_repository_budget_file_is_valid(self):
        budget = runner.load_budget(ROOT)
        self.assertEqual(budget.test_ms, 100)
        self.assertEqual(budget.module_ms, 2000)


class TestMapTests(unittest.TestCase):
    def test_the_map_lists_each_app_file_with_the_modules_that_ran_it(self):
        app_a = str(ROOT / "backend" / "app" / "a.py")
        app_b = str(ROOT / "backend" / "app" / "b.py")
        ran = {"tests.test_one": {app_a: [1]}, "tests.test_two": {app_a: [3], app_b: []}, "": {app_b: [1]}}

        class Data:
            query = None

            def measured_contexts(self):
                return set(ran)

            def set_query_contexts(self, contexts):
                self.query = contexts

            def measured_files(self):
                return {app_a, app_b}

            def lines(self, name):
                return ran[self.query[0]].get(name) if self.query else None

        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "map.json"
            runner.write_test_map(ROOT, Data(), output)
            files = json.loads(output.read_text(encoding="utf-8"))["files"]
        # The worker's start-up context ("") and a file a module never ran are left out.
        self.assertEqual(files, {"backend/app/a.py": ["tests.test_one", "tests.test_two"]})

    def test_only_a_passing_whole_suite_writes_the_map(self):
        source = (ROOT / "scripts" / "run_backend_tests.py").read_text(encoding="utf-8")
        self.assertIn("whole_suite=not args.modules", source)


class WorkerTests(unittest.TestCase):
    def test_phase_timings_preserve_cleanup_after_failed_setup_and_restore_hooks(self):
        cleaned = []

        class Sample(unittest.TestCase):
            def setUp(self):
                self.addCleanup(cleaned.append, self._testMethodName)
                if self._testMethodName == "test_setup_error":
                    raise ValueError("fixture")

            def test_setup_error(self):
                self.fail("unreachable")

            def test_body(self):
                pass

        cases = [Sample("test_setup_error"), Sample("test_body")]
        with mock.patch.object(worker, "time") as clock:
            clock.perf_counter.side_effect = iter(range(100))
            result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=worker.TimedResult).run(
                unittest.TestSuite(cases)
            )
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(cleaned, ["test_setup_error", "test_body"])
        self.assertEqual(result.phases[0], dict(setup_s=1, body_s=0, teardown_s=0, cleanup_s=1))
        self.assertEqual(result.phases[1], dict(setup_s=1, body_s=1, teardown_s=1, cleanup_s=1))
        self.assertTrue(all("_callSetUp" not in vars(case) for case in cases))

    def test_timed_result_records_every_test_and_its_outcome(self):
        class Sample(unittest.TestCase):
            def test_ok(self):
                pass

            def test_fails(self):
                self.fail("no")

            @unittest.skip("not here")
            def test_skipped(self):
                pass

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Sample)
        result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=worker.TimedResult).run(suite)
        outcomes = {test_id.rsplit(".", 1)[1]: outcome for test_id, _seconds, outcome in result.timings}
        self.assertEqual(outcomes, {"test_ok": "ok", "test_fails": "fail", "test_skipped": "skip"})
        self.assertTrue(all(seconds >= 0 for _id, seconds, _outcome in result.timings))

    def test_a_thread_a_module_leaves_running_is_reported(self):
        state = worker_state.WorkerState(root=ROOT)
        state.threads_before = {thread.ident for thread in threading.enumerate()}
        release = threading.Event()
        thread = threading.Thread(target=release.wait, name="left-behind", daemon=False)
        thread.start()
        try:
            self.assertIn("thread left running: left-behind", state._running_leftovers())
        finally:
            release.set()
            thread.join()
        self.assertEqual(state._running_leftovers(), [])
        from concurrent.futures import ThreadPoolExecutor

        pool = ThreadPoolExecutor(1, thread_name_prefix="kept-pool")
        try:
            pool.submit(lambda: None).result()
            self.assertEqual(state._running_leftovers(), [])
        finally:
            pool.shutdown()

    def test_a_worker_whose_reset_failed_retires_and_its_leaks_are_shown(self):
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            class Process:
                returncode = 0

                def __init__(self):
                    self.lines = []

                    class Stdin:
                        def write(inner, text):
                            command = json.loads(text)
                            report = module_report(command["module"], [("tests.test_a.T.test", 0.001, "ok")])
                            report["leaks"] = [worker.RESET_FAILED]
                            Path(command["report"]).parent.mkdir(parents=True, exist_ok=True)
                            Path(command["report"]).write_text(json.dumps(report), encoding="utf-8")
                            self.lines.append(f"{runner.DONE_MARK} {command['module']} {worker.RETIRE_WORD}\n")

                        def flush(inner):
                            pass

                    self.stdin = Stdin()

                @property
                def stdout(self):
                    return iter(self.lines)

                def wait(self, timeout=None):
                    return 0

            module_worker = runner.ModuleWorker.__new__(runner.ModuleWorker)
            module_worker.options = SimpleNamespace(data_dir=lambda module: root / module)
            module_worker.ready = True
            module_worker.process = Process()
            code, output, report = module_worker.run("tests.test_a")
        self.assertEqual(code, 0)
        self.assertFalse(module_worker.ready)
        self.assertIn(worker.RESET_FAILED, output)

    def test_a_module_without_tests_does_not_pass(self):
        name = "spec134_empty_test_module"
        sys.modules[name] = types.ModuleType(name)
        try:
            report = worker.run_module_in_process(name, io.StringIO())
        finally:
            del sys.modules[name]
        self.assertFalse(report["ok"])
        self.assertEqual(report["tests_run"], 0)

    def test_rebase_moves_paths_and_database_urls_under_the_old_root_only(self):
        old = os.path.join("C:" + os.sep, "data", "one")
        new = os.path.join("C:" + os.sep, "data", "two")
        self.assertEqual(worker_state._rebase(Path(old) / "cache", old, new), Path(new) / "cache")
        self.assertIsNone(worker_state._rebase(Path(old + "x") / "cache", old, new))
        url = "sqlite:///" + old.replace(os.sep, "/") + "/cellxplorer.db"
        self.assertEqual(
            worker_state._rebase(url, old, new),
            "sqlite:///" + new.replace(os.sep, "/") + "/cellxplorer.db",
        )
        self.assertIsNone(worker_state._rebase("unrelated", old, new))
        self.assertIsNone(worker_state._rebase(42, old, new))

    def test_reloaded_config_does_not_strand_earlier_service_paths(self):
        state = worker_state.WorkerState(root=ROOT)
        with TemporaryDirectory() as work:
            previous = Path(work) / "prior-module"
            fixture = Path(work) / "isolated-golden"
            target = Path(work) / "next"
            state.current_data = previous
            config = SimpleNamespace(APP_DATA_DIR=fixture, **{
                key: fixture / key for key in worker_state.CONFIG_DIR_NAMES
            })
            service = SimpleNamespace(CACHE_DIR=previous / "cache")
            with mock.patch.dict(sys.modules, {"app.config": config, "app.services.sample": service}), \
                    mock.patch.dict(os.environ), mock.patch.object(worker_state, "APP_PACKAGES", ("app",)):
                sys.modules.pop("app.db", None)
                state.before_module(target, {})
                self.assertEqual(config.APP_DATA_DIR, target)
                self.assertEqual(service.CACHE_DIR, target / "cache")

    def test_helpers_imported_by_bare_name_from_tests_or_scripts_are_dropped(self):
        roots = tuple(os.path.normcase(str(ROOT / folder)) for folder in ("tests", "scripts"))
        helper = SimpleNamespace(__file__=str(ROOT / "tests" / "golden_analysis_support.py"))
        script = SimpleNamespace(__file__=str(ROOT / "scripts" / "profile_analysis_families.py"))
        app_module = SimpleNamespace(__file__=str(ROOT / "backend" / "app" / "config.py"))
        nested = SimpleNamespace(__file__=str(ROOT / "tests" / "fixtures" / "x.py"))
        self.assertTrue(worker_state._is_test_helper("golden_analysis_support", helper, roots))
        self.assertTrue(worker_state._is_test_helper("profile_analysis_families", script, roots))
        self.assertFalse(worker_state._is_test_helper("app.config", app_module, roots))
        self.assertFalse(worker_state._is_test_helper("x", nested, roots))
        self.assertFalse(worker_state._is_test_helper("json", SimpleNamespace(), roots))
        for own in worker_state.WORKER_MODULES:
            own_module = SimpleNamespace(__file__=str(ROOT / "scripts" / f"{own}.py"))
            self.assertFalse(worker_state._is_test_helper(own, own_module, roots))

    def test_worker_state_restores_the_environment_and_working_folder(self):
        state = worker_state.WorkerState(root=ROOT)
        cwd = os.getcwd()
        with TemporaryDirectory() as temp_dir:
            with mock.patch.dict(sys.modules, {}, clear=False):
                for package in worker_state.APP_PACKAGES:
                    sys.modules.pop(f"{package}.config", None)
                try:
                    state.before_module(Path(temp_dir) / "m", {"EXTRA": "1"})
                    self.assertEqual(os.environ["CELLXPLORER_DATA"], str(Path(temp_dir) / "m"))
                    self.assertEqual(os.environ["EXTRA"], "1")
                    os.environ["LEFT_BEHIND"] = "x"
                    os.chdir(temp_dir)
                finally:
                    saved_modules = dict(sys.modules)
                    state.after_module()
                    for name, module in saved_modules.items():
                        sys.modules.setdefault(name, module)
        self.assertNotIn("LEFT_BEHIND", os.environ)
        self.assertNotIn("EXTRA", os.environ)
        self.assertEqual(os.getcwd(), cwd)


if __name__ == "__main__":
    unittest.main()
