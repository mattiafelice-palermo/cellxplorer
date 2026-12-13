#!/usr/bin/env python3
"""Run backend modules and frontend policy files in one bounded test pool."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preflight_lock import preflight_lock  # noqa: E402


DONE_MARK = "@@cellxplorer-test-worker-done"
READY_MARK = "@@cellxplorer-test-worker-ready"

FRONTEND_POLICY_SKIP_MESSAGE = (
    "SKIP: frontend policy tests (unchanged since last successful run)"
)


@dataclass(frozen=True)
class TaskResult:
    name: str
    kind: str
    exit_code: int
    output: str
    duration: float
    data_dir: str | None = None
    report: dict | None = None
    # Worker mode: the slot that ran the module and the modules it ran before,
    # so a failure that depends on an earlier module can be traced.
    worker: dict | None = None


BUDGET_FILE = Path("tests") / "test_time_budget.json"
REPORT_FILE = Path(".test-cellxplorer") / "test-report.json"
DEFAULT_TEST_BUDGET_MS = 100
DEFAULT_MODULE_BUDGET_MS = 2000
GITHUB_FAIL_FACTOR = 10
REFERENCE_MODULE = "tests.test_time_capacity_reference"
PRIVATE_MB_MODULE = "tests.test_private_mb_release"
# Real child-process tests retain their production fan-out. Limit how many
# independent pools and disposable servers can start together.
CHILD_HEAVY = {"tests.test_" + name for name in (
    "import_search", "import_search_live", "import_search_parity", "import_search_header_pool",
    "time_capacity_workers", "analysis_engine", "mcp_access_guard", "mcp_bulk_raw",
    "mcp_bridge_protocol", "benchmark_network_reads",
)}


def has_private_corpus(root: Path) -> bool:
    return Path(os.environ.get("CELLXPLORER_PRIVATE_CORPUS", root / ".local-regression/parser-corpus")).is_dir()


def reference_jobs(root: Path, jobs: int) -> int:
    """Reserve up to a quarter of the test slots for the local reference collections."""
    if os.environ.get("CELLXPLORER_REFERENCE_REPORT") or not (has_private_corpus(root) or (root / "data/maccor-audit").is_dir()):
        return 1
    return max(1, min(4, jobs // 4))


def repo_root(start: Path | None = None) -> Path:
    return (start or Path(__file__).resolve()).parents[1]


def discover_test_modules(tests_dir: Path) -> list[str]:
    return sorted(f"tests.{path.stem}" for path in tests_dir.glob("test_*.py"))


def discover_frontend_test_files(tests_dir: Path) -> list[Path]:
    return sorted(tests_dir.glob("*.test.ts"))


def split_selection(root: Path, names: list[str]) -> tuple[list[str], list[Path]]:
    """Map command-line names to backend modules and frontend test files.

    ``tests.test_x``, ``tests/test_x.py`` and ``test_x`` name a backend module;
    a path ending in ``.test.ts`` names a frontend file.
    """
    backend: list[str] = []
    frontend: list[Path] = []
    for raw in names:
        name = raw.replace("\\", "/")
        if name.endswith(".test.ts"):
            path = Path(name)
            frontend.append(path if path.is_absolute() else root / path)
            continue
        if name.endswith(".py"):
            name = name[:-3]
        name = name.replace("/", ".")
        if not name.startswith("tests."):
            name = f"tests.{name}"
        if name not in backend:
            backend.append(name)
    return backend, frontend


def cpu_budget() -> int:
    raw = os.environ.get("CELLXPLORER_PREFLIGHT_CPU_BUDGET")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return os.cpu_count() or 4


def default_jobs() -> int:
    return max(1, min(16, cpu_budget()))


def effective_test_jobs(requested: int, task_count: int) -> int:
    return max(1, min(requested, task_count, cpu_budget()))


def effective_backend_jobs(requested: int, module_count: int) -> int:
    """Backward-compatible name for callers that used the old backend-only runner."""
    return effective_test_jobs(requested, module_count)


def ndax_worker_budget(test_pool_jobs: int) -> int:
    """Leave room for the shared pool and the two non-test preflight stages."""
    reserve = test_pool_jobs + 2
    return max(1, min(12, cpu_budget() - reserve))


def _merge_output(stdout: str, stderr: str) -> str:
    output = stdout
    if stderr:
        if output and not output.endswith("\n"):
            output += "\n"
        output += stderr
    return output


def module_report_path(data_dir: Path) -> Path:
    return data_dir.parent / "_reports" / f"{data_dir.name}.json"


def read_module_report(path: Path) -> dict | None:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) else None


def fresh_data_dir(data_dir: Path) -> None:
    """Empty a module's data folder, as a fresh process with its own temporary root would see it.

    Some modules point the app at their own temporary folder when imported; in a
    worker the app is already imported, so they use this folder, and an earlier
    run's caches must not be in it.
    """
    shutil.rmtree(data_dir, ignore_errors=True)
    data_dir.mkdir(parents=True, exist_ok=True)


def worker_args(root, case_file):
    if case_file is None:
        return [str(root / "scripts" / "test_worker.py")]
    return [str(Path(__file__).with_name("test_worker.py")), "--case-file", str(case_file)]


def run_module(
    *,
    python_executable: str,
    root: Path,
    module: str,
    data_dir: Path,
    backend_jobs: int,
    case_file: Path | None = None,
) -> tuple[str, int, str, str]:
    env = os.environ.copy()
    env["CELLXPLORER_DATA"] = str(data_dir)
    env.update(test_environment(backend_jobs))
    fresh_data_dir(data_dir)
    report_path = module_report_path(data_dir)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        completed = subprocess.run(
            [
                python_executable,
                *worker_args(root, case_file),
                "--module",
                module,
                "--report",
                str(report_path),
            ],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            shell=False,
        )
        output = _merge_output(completed.stdout, completed.stderr)
        exit_code = completed.returncode
    except OSError as exc:
        output = str(exc)
        exit_code = 1
    return module, exit_code, output, str(data_dir)


def run_module_timed(**kwargs) -> tuple[str, int, str, str, float]:
    started = time.monotonic()
    module, exit_code, output, data_dir = run_module(**kwargs)
    return module, exit_code, output, data_dir, time.monotonic() - started


# --- Frontend files in shared Node processes (Spec 134) ---------------------

NODE_REPORTER = Path("scripts") / "node_test_reporter.mjs"
FRONTEND_FILES_PER_SHARD = 12
# A frontend file that must not share its Node process says so on a line of its own.
FRONTEND_PROCESS_MARK = "// test-isolation: process"
NODE_SHARED_PROCESS_FLAG = "--experimental-test-isolation=none"


def frontend_shards(files: list[Path], last: dict[str, float], jobs: int, root: Path) -> list[list[Path]]:
    """Group frontend files into a few Node processes, balanced by the last run's times.

    ``node --test`` starts two processes per file; 180 files spent more time
    starting Node than testing. Files that declare ``FRONTEND_PROCESS_MARK`` run alone.
    """
    alone, shared = [], []
    for path in files:
        try:
            marked = FRONTEND_PROCESS_MARK in path.read_text(encoding="utf-8").splitlines()
        except OSError:
            marked = False
        (alone if marked else shared).append(path)
    # On a small pool, leave a second round of work for a worker that
    # finishes early instead of assigning 45+ files per process on CI.
    # Bound Node startup costs on larger pools and on serial runs.
    small_pool_target = math.ceil(len(shared) / (2 * FRONTEND_FILES_PER_SHARD))
    cap = jobs if jobs <= 1 else max(jobs, min(jobs * 2, small_pool_target))
    count = min(max(1, cap), math.ceil(len(shared) / FRONTEND_FILES_PER_SHARD))
    shards: list[list[Path]] = [[] for _ in range(count)]
    loads = [0.0] * count

    def cost(path: Path) -> float:
        return last.get(path.relative_to(root).as_posix(), 1.0)

    for path in sorted(shared, key=lambda item: (-cost(item), item.name)):
        index = min(range(count), key=lambda position: (loads[position], len(shards[position])))
        shards[index].append(path)
        loads[index] += cost(path)
    return [[path] for path in alone] + [sorted(shard) for shard in shards if shard]


def run_frontend_shard(
    *,
    node_executable: str,
    root: Path,
    files: list[Path],
    results_path: Path,
    case_file: Path | None = None,
) -> tuple[int, str, float]:
    """Run ``files`` in one Node process; per-test results go to ``results_path`` as JSON lines."""
    results_path.parent.mkdir(parents=True, exist_ok=True)
    results_path.unlink(missing_ok=True)
    filters = []
    if case_file:
        scopes = json.loads(case_file.read_bytes())
        # A Node name pattern applies to the whole process. Keep each filtered
        # file in its own shard so identical titles in other files cannot run.
        names = scopes[files[0].relative_to(root).as_posix()]
        if names is not None:
            if len(files) != 1:
                raise ValueError("Ambiguous Node case selection")
            pattern = "|".join(re.escape(n.split("::", 1)[1]) for n in names) or "(?!)"
            filters.append(f"--test-name-pattern=^(?:{pattern})$")
    command = [
        node_executable,
        "--test",
        *filters,
        # The experimental spelling: Node 22 (GitHub's runner) rejects ``--test-isolation``,
        # which only Node 23.6+ knows; Node 24 accepts both.
        NODE_SHARED_PROCESS_FLAG,
        f"--test-reporter={(root / NODE_REPORTER).as_uri()}",
        f"--test-reporter-destination={results_path}",
        "--test-reporter=spec",
        "--test-reporter-destination=stdout",
        *(str(path) for path in files),
    ]
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command, cwd=root, env=os.environ.copy(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", shell=False,
        )
        return completed.returncode, _merge_output(completed.stdout, completed.stderr), time.monotonic() - started
    except OSError as exc:
        return 1, str(exc), time.monotonic() - started


def frontend_shard_results(
    root: Path, files: list[Path], results_path: Path, exit_code: int, output: str, duration: float,
    *, import_only=False,
) -> list[TaskResult]:
    """One result per file from a shard's JSON lines; a crash fails every file without results."""
    per_file: dict[str, list] = {path.resolve().as_posix().lower(): [] for path in files}
    errors: dict[str, list[str]] = {key: [] for key in per_file}
    for line in _read_text(results_path).splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        key = Path(item.get("file") or "").resolve().as_posix().lower()
        if key not in per_file:
            continue
        per_file[key].append(item)
        if item.get("outcome") == "fail" and item.get("error"):
            errors[key].append(f"✖ {item.get('name')}\n{item['error']}")
    # Node failed but no test says why (an error after the tests, an unhandled
    # rejection, process.exitCode, a throwing describe): no file in the shard
    # can be trusted to have passed.
    any_failed = any(item.get("outcome") == "fail" for items in per_file.values() for item in items)
    unattributed = exit_code != 0 and not any_failed
    results = []
    for path in files:
        key = path.resolve().as_posix().lower()
        label = path.relative_to(root).as_posix()
        items = per_file[key]
        # The reporter omits describe() containers. All tests in a file can
        # therefore be nested. Keep their outcomes even at nonzero depth.
        failed = any(item.get("outcome") == "fail" for item in items)
        # A file with no results never ran (an earlier file ended the process) or
        # holds no tests; either way it has not passed.
        missing = not items and not import_only
        file_exit = 1 if failed or missing or unattributed else 0
        text = "\n\n".join(errors[key])
        if missing:
            text = (text + "\n\n" if text else "") + "No test results from this file."
        if missing or unattributed:
            text = (text + "\n\n" if text else "") + f"Node exited with code {exit_code}.\n" + output
        report = {
            "module": label,
            "frontend": True,
            "tests": [
                [f"{label}::{item.get('name')}", round(float(item.get("ms", 0)) / 1000, 6),
                 {"todo": "skip"}.get(item.get("outcome"), item.get("outcome"))]
                for item in items
            ],
        }
        level = min((item.get("nesting", 0) for item in items), default=0)
        measured_ms = sum(float(item.get("ms", 0)) for item in items if item.get("nesting", 0) == level)
        file_s = measured_ms / 1000 if len(files) > 1 else duration
        results.append(TaskResult(label, "frontend", file_exit, text, file_s, report=report))
    return results


def previous_durations(path: Path) -> dict[str, float]:
    """Bootstrap from an old runner report only. New reports may be targeted."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if "timeline" in data or any(item.get("exit_code") for item in data["modules"]):
            return {}
        return {
            str(item["name"]): float(item["duration_s"])
            for item in data.get("modules", [])
            if 0 <= float(item["duration_s"]) < math.inf
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
        return {}


def history_path(root: Path, report: Path, jobs: int) -> Path:
    """One local schedule per report, checkout, pool size and reference workload."""
    chain = bool(os.environ.get("CELLXPLORER_REFERENCE_CHAIN")) or (
        root / ".local-regression/time-capacity/cell-41/manifest.json"
    ).is_file()
    profile = (has_private_corpus(root), (root / "data/maccor-audit").is_dir(), chain)
    flags = "".join(str(int(present)) for present in profile)
    checkout = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()[:10]
    return report.with_name(f"{report.name}.history-{checkout}-{jobs}-{flags}.json")


def read_history(path: Path) -> dict[str, list[float]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != 1:
            return {}
        return {
            name: values for name, values in data["samples"].items()
            if isinstance(values, list) and 1 <= len(values) <= 5
            and all(type(v) in (float, int) and 0 <= v < 1e9 for v in values)
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {}


def write_history(path: Path, history: dict[str, list[float]], results: list[TaskResult],
                  frontend_skipped: bool) -> None:
    samples = {k: v for k, v in history.items() if frontend_skipped and k.startswith("frontend/")}
    for item in results:
        samples[item.name] = [*history.get(item.name, [])[-4:], round(item.duration, 6)]
    write_json(path, {"version": 1, "samples": samples})


def _print_slowest(results: list[TaskResult]) -> None:
    print("\nSlowest test files/modules:")
    for result in sorted(results, key=lambda item: item.duration, reverse=True)[:10]:
        print(f"{result.duration:5.1f} s  {result.name}")
    tests = [
        (seconds, test_id)
        for result in results
        if result.report
        for test_id, seconds, _outcome in result.report.get("tests", [])
    ]
    if tests:
        print("\nSlowest tests:")
        for seconds, test_id in sorted(tests, reverse=True)[:10]:
            print(f"{seconds * 1000:7.0f} ms  {test_id}")


# --- Time budget (Spec 134 Part A) ------------------------------------------


@dataclass(frozen=True)
class Budget:
    test_ms: float
    module_ms: float
    tests: dict[str, float]
    modules: dict[str, float]

    def for_test(self, test_id: str) -> float:
        """The limit for a test: its own entry, else its class's or module's, else the default.

        A frontend test id is ``file.test.ts::name``; its file is its module.
        """
        if test_id in self.tests:
            return self.tests[test_id]
        if "::" in test_id:
            return self.tests.get(test_id.split("::", 1)[0], self.test_ms)
        parts = test_id.split(".")
        for end in range(len(parts), 0, -1):
            key = ".".join(parts[:end])
            if key in self.tests:
                return self.tests[key]
        return self.test_ms

    def for_module(self, module: str) -> float:
        return self.modules.get(module, self.module_ms)


def load_budget(root: Path) -> Budget:
    """Read ``tests/test_time_budget.json``; every entry must give its reason."""
    path = root / BUDGET_FILE
    data: dict = {}
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    tests: dict[str, float] = {}
    modules: dict[str, float] = {}
    for section, target in (("tests", tests), ("modules", modules)):
        for key, entry in (data.get(section) or {}).items():
            if not isinstance(entry, dict) or not str(entry.get("reason", "")).strip():
                raise ValueError(f"{BUDGET_FILE}: {section}[{key!r}] needs a reason")
            target[key] = float(entry["ms"])
    return Budget(
        test_ms=float(data.get("default_test_ms", DEFAULT_TEST_BUDGET_MS)),
        module_ms=float(data.get("default_module_ms", DEFAULT_MODULE_BUDGET_MS)),
        tests=tests,
        modules=modules,
    )


@dataclass(frozen=True)
class BudgetFinding:
    name: str
    measured_ms: float
    limit_ms: float
    is_module: bool = False

    @property
    def factor(self) -> float:
        return self.measured_ms / self.limit_ms if self.limit_ms else float("inf")


def module_measured_ms(report: dict) -> float:
    """A module's own time: import, fixtures and tests, without interpreter start."""
    return (float(report.get("import_s", 0.0)) + float(report.get("run_s", 0.0))) * 1000


def check_budget(results: list[TaskResult], budget: Budget) -> list[BudgetFinding]:
    findings: list[BudgetFinding] = []
    for result in results:
        report = result.report
        if not report:
            continue
        for test_id, seconds, outcome in report.get("tests", []):
            if outcome == "skip":
                continue
            limit = budget.for_test(test_id)
            if seconds * 1000 > limit:
                findings.append(BudgetFinding(test_id, seconds * 1000, limit))
        measured = module_measured_ms(report)
        limit = budget.for_module(result.name)
        if measured > limit:
            findings.append(BudgetFinding(result.name, measured, limit, is_module=True))
    return sorted(findings, key=lambda item: item.factor, reverse=True)


def report_budget(findings: list[BudgetFinding], *, enforce: bool) -> int:
    """Module totals are advisory. CI enforces the multiplier on individual tests only."""
    if not findings:
        return 0
    print(f"\n{len(findings)} tests/modules over their time budget (tests/test_time_budget.json):")
    for finding in findings[:40]:
        print(
            f"{finding.measured_ms:8.0f} ms  (limit {finding.limit_ms:.0f} ms, "
            f"{finding.factor:4.1f}x)  {finding.name}" + (" [module warning]" if finding.is_module else "")
        )
    if len(findings) > 40:
        print(f"... and {len(findings) - 40} more (see {REPORT_FILE.as_posix()}).")
    severe = [item for item in findings if not item.is_module and item.factor > GITHUB_FAIL_FACTOR]
    if enforce and severe:
        print(
            f"\n{len(severe)} individual tests over {GITHUB_FAIL_FACTOR}x their budget: failing (CI enforces this).",
            file=sys.stderr,
        )
        for finding in severe:
            print(f"  {finding.name}: {finding.measured_ms:.0f} ms", file=sys.stderr)
        return 1
    return 0


def write_run_report(path: Path, results: list[TaskResult], *, wall_s: float, jobs: int, timeline: list) -> None:
    last = max((event for event in timeline if "files" in event), key=lambda e: e["end_s"], default=None)
    if last:
        print(f"Last task: {last['name']} on slot {last['slot']} at {last['end_s']:.2f} s")
    finished = {event["slot"]: event["end_s"] for event in timeline}
    idle = [round(max(0, wall_s - finished.get(i, 0)), 6) for i in range(jobs)]
    if idle:
        print(f"Idle time at pool end per worker: mean {statistics.mean(idle):.2f} s, "
              f"max {max(idle):.2f} s (reference reservations count as busy).")
    payload = {
        "preflight_run": os.environ.get("CELLXPLORER_PREFLIGHT_RUN_ID"),
        "wall_s": round(wall_s, 3),
        "jobs": jobs,
        "timeline": sorted(timeline, key=lambda e: e["start_s"]),
        "idle_tail_s": idle,
        "modules": [
            {
                "name": result.name,
                "kind": result.kind,
                "exit_code": result.exit_code,
                "duration_s": round(result.duration, 3),
                **({"worker": result.worker} if result.worker else {}),
                **({"report": result.report} if result.report else {}),
            }
            for result in sorted(results, key=lambda item: item.name)
        ],
    }
    write_json(path, payload)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Named runs can finish at the same time as a whole suite.
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def test_map_path(root: Path) -> Path:
    """Where a coverage run leaves the quick preflight's map (Spec 134 Part H.3)."""
    return root / ".test-cellxplorer" / "test-map.json"


def write_test_map(root: Path, data, output: Path, *, modules_run: int = 0) -> None:
    """``{app file: [test modules that ran a line of it]}`` from per-module coverage contexts."""
    modules: dict[str, set[str]] = {}
    for context in sorted(data.measured_contexts()):
        if not context.startswith("tests."):
            continue
        data.set_query_contexts([context])
        for name in data.measured_files():
            if data.lines(name):
                relative = Path(name).resolve().relative_to(root.resolve()).as_posix()
                modules.setdefault(relative, set()).add(context)
    data.set_query_contexts(None)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "_doc": "Written by a whole-suite run_backend_tests.py --coverage; read by preflight.py --quick.",
        "complete": True,
        "modules_run": modules_run,
        "files": {name: sorted(found) for name, found in sorted(modules.items())},
    }
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=0), encoding="utf-8")
    os.replace(temporary, output)


def write_coverage_summary(
    root: Path, parts: Path, output: Path, *, whole_suite: bool = False, module_count: int = 0
) -> None:
    """Combine the workers' coverage data into ``{file: {"covered": [...], "missing": [...]}}``."""
    import coverage  # noqa: PLC0415 - development-only dependency

    # combine() reads the workers' ``.coverage.*`` files beside the data file.
    combined = coverage.Coverage(
        data_file=str(parts / ".coverage"),
        source=[str(root / "backend" / "app")],
        config_file=False,
    )
    combined.combine([str(parts)], keep=True)
    combined.save()
    raw = output.with_suffix(".raw.json")
    combined.json_report(outfile=str(raw), show_contexts=False)
    data = json.loads(raw.read_text(encoding="utf-8"))
    summary = {}
    for name, entry in data.get("files", {}).items():
        relative = Path(name).resolve().relative_to(root.resolve()).as_posix()
        summary[relative] = {
            "covered": entry.get("executed_lines", []),
            "missing": entry.get("missing_lines", []),
        }
    if whole_suite:
        # Only a run of every module can say which modules a file needs; a
        # targeted run would map most files to the few modules it ran.
        write_test_map(root, combined.get_data(), test_map_path(root), modules_run=module_count)
    totals = data.get("totals", {})
    output.write_text(
        json.dumps({"totals": totals, "files": summary}, indent=0, sort_keys=True), encoding="utf-8"
    )
    raw.unlink(missing_ok=True)
    print(
        f"\nCoverage of backend/app: {totals.get('covered_lines', 0)} of "
        f"{totals.get('num_statements', 0)} lines ({totals.get('percent_covered', 0):.1f}%), "
        f"written to {output}."
    )


# --- Running the tasks (Spec 134 Part B) ------------------------------------


ISOLATED_MARK = "ISOLATED_PROCESS = True"


def isolated_modules(root: Path, modules: list[str]) -> set[str]:
    """Modules that declare ``ISOLATED_PROCESS = True`` and get a fresh interpreter."""
    isolated: set[str] = set()
    for module in modules:
        path = root / (module.replace(".", "/") + ".py")
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if any(line.strip() == ISOLATED_MARK for line in text.splitlines()):
            isolated.add(module)
    return isolated


@dataclass(frozen=True)
class RunOptions:
    python_executable: str
    node_executable: str | None
    root: Path
    data_root: Path
    short_names: bool
    jobs: int
    isolated: set[str]
    serve: bool = True
    fixture_root: Path | None = None
    case_file: Path | None = None

    def data_dir(self, module: str) -> Path:
        return self.data_root / module_data_name(module, short=self.short_names)


def test_environment(jobs: int) -> dict[str, str]:
    return {
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "CELLXPLORER_BACKEND_TEST_PARALLEL": "1",
        "CELLXPLORER_BACKEND_TEST_JOBS": str(jobs),
        "CELLXPLORER_NDAX_MAX_WORKERS": str(ndax_worker_budget(jobs)),
    }


class ModuleWorker:
    """One long-lived ``test_worker.py --serve`` process: the app imported once."""

    def __init__(self, options: RunOptions, index: int):
        self.options = options
        self.home = options.data_root / f"_w{index}"
        if self.home.exists():
            shutil.rmtree(self.home, ignore_errors=True)
        self.home.mkdir(parents=True, exist_ok=True)
        self.reports = options.data_root / "_reports"
        self.reports.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(test_environment(options.jobs))
        env["CELLXPLORER_DATA"] = str(self.home)
        if options.fixture_root is not None:
            env["CELLXPLORER_TEST_FIXTURES"] = str(options.fixture_root)
        env["PYTHONIOENCODING"] = "utf-8"
        self.stderr_path = self.home / "worker-stderr.log"
        self._stderr = open(self.stderr_path, "wb")
        self.process = subprocess.Popen(
            [
                options.python_executable,
                *worker_args(options.root, options.case_file),
                "--serve",
                "--report-dir",
                str(self.reports),
            ],
            cwd=options.root,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=False,
        )
        self.ready = self._wait_for(READY_MARK) is not None

    def _wait_for(self, mark: str) -> str | None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            if line.startswith(mark):
                return line
        return None

    def run(self, module: str) -> tuple[int, str, dict | None]:
        data_dir = self.options.data_dir(module)
        fresh_data_dir(data_dir)
        report_path = module_report_path(data_dir)
        if not self.ready:
            return 1, "The test worker did not start.\n" + self._stderr_text(), None
        command = json.dumps(
            {"module": module, "data_dir": str(data_dir), "report": str(report_path)}
        )
        try:
            assert self.process.stdin is not None
            self.process.stdin.write(command + "\n")
            self.process.stdin.flush()
        except OSError:
            self.ready = False
            return 1, "The test worker stopped.\n" + self._stderr_text(), None
        done = self._wait_for(DONE_MARK)
        output = _read_text(report_path.with_suffix(".log"))
        report = read_module_report(report_path) if done else None
        if done is None:
            self.ready = False
            self.process.wait()
            return (
                1,
                output
                + f"\nThe test worker exited (code {self.process.returncode}) while running "
                f"{module}.\n"
                + self._stderr_text(),
                None,
            )
        if done.split()[-1] == "retire":
            # Its reset failed; the slot starts a fresh worker for the next module.
            self.ready = False
            self.process.wait()
        if report is None:
            return 1, output + "\nThe test worker wrote no report.", None
        if report.get("leaks"):
            output += "\nLeft behind by this module:\n" + "\n".join(f"- {item}" for item in report["leaks"])
        return (0 if report.get("ok") else 1), output, report

    def _stderr_text(self) -> str:
        try:
            self._stderr.flush()
        except OSError:
            pass
        return _read_text(self.stderr_path)

    def close(self) -> None:
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        try:
            self._stderr.close()
        except OSError:
            pass


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def print_result(result: TaskResult) -> None:
    leaks = (result.report or {}).get("leaks") or []
    if result.exit_code == 0:
        print(f"PASS {result.name} ({result.duration:.2f} s)", flush=True)
        if leaks:
            print(f"WARN {result.name} left behind: {'; '.join(leaks)}", flush=True)
    else:
        print(
            f"FAIL {result.name} (exit {result.exit_code}, {result.duration:.2f} s)",
            file=sys.stderr,
            flush=True,
        )


def run_tasks(
    task_specs: list[tuple[str, str, Path | list[Path] | None]],
    options: RunOptions,
    *,
    on_result,
    run_started: float,
) -> tuple[list[TaskResult], list[dict]]:
    """Run every task on ``options.jobs`` slots; each slot keeps one module worker."""
    pending = list(task_specs)
    reserved = 0
    released = threading.Event()
    if any(name == REFERENCE_MODULE for _, name, _ in pending):
        reserved = reference_jobs(options.root, options.jobs) - 1
        if reserved:
            pending.sort(key=lambda task: task[1] != REFERENCE_MODULE)
    lock = threading.Lock()
    results: list[TaskResult] = []
    timeline: list[dict] = []
    errors: list[str] = []

    # Keep the last slots available for child-heavy modules. The first
    # slots can be reserved by the matrix and must never be needed here.
    pool_slots = max(1, options.jobs // 3)

    def take(index):
        with lock:
            if index >= options.jobs - pool_slots:
                # Only these workers can drain the child-process queue.
                # Never delay a reserved matrix or leave a whole pool of
                # long-running processes waiting behind ordinary modules.
                if pending and pending[0][1] != REFERENCE_MODULE:
                    for position, task in enumerate(pending):
                        if task[1] in CHILD_HEAVY:
                            return pending.pop(position)
                return pending.pop(0) if pending else None
            for position, task in enumerate(pending):
                if task[1] not in CHILD_HEAVY:
                    return pending.pop(position)
            return None

    def slot(index: int) -> None:
        worker: ModuleWorker | None = None
        earlier: list[str] = []
        name = "initialization"

        def record(kind, label, start, **fields):
            event = dict(slot=index, kind=kind, name=label, start_s=round(start - run_started, 6),
                         end_s=round(time.monotonic() - run_started, 6), **fields)
            with lock:
                timeline.append(event)

        def close_worker():
            if worker is not None:
                start = time.monotonic()
                worker.close()
                record("close", "worker close", start)

        try:
            if index < reserved:
                start = time.monotonic()
                released.wait()
                record("reserved", REFERENCE_MODULE, start)
            while (task := take(index)) is not None:
                kind, name, test_path = task
                started = time.monotonic()
                process_times = {}
                result = run_one(kind, name, test_path, options, process_times)
                if result is None:
                    if worker is None or not worker.ready:
                        close_worker()
                        launch = time.monotonic()
                        worker = ModuleWorker(options, index)
                        record("start", "worker start", launch, ready=worker.ready)
                        earlier = []
                    started = time.monotonic()
                    exit_code, output, report = worker.run(name)
                    result = TaskResult(
                        name,
                        kind,
                        exit_code,
                        output,
                        time.monotonic() - started,
                        str(options.data_dir(name)),
                        report,
                        {"slot": index, "after": list(earlier)},
                    )
                    earlier.append(name)
                items = result if isinstance(result, list) else [result]
                record(kind, name, started, files=[item.name for item in items], **process_times)
                if name == REFERENCE_MODULE:
                    released.set()
                with lock:
                    for item in items:
                        results.append(item)
                        on_result(item)
        except BaseException as exc:
            with lock:
                errors.append(f"slot {index}, {name}: {type(exc).__name__}: {exc}")
        finally:
            if name == REFERENCE_MODULE:
                released.set()
            try:
                close_worker()
            except BaseException as exc:
                with lock:
                    errors.append(f"slot {index}, worker close: {type(exc).__name__}: {exc}")

    threads = [
        threading.Thread(target=slot, args=(index,), name=f"test-slot-{index}", daemon=True)
        for index in range(options.jobs)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    expected = Counter()
    for kind, name, paths in task_specs:
        if kind == "frontend":
            for path in paths if isinstance(paths, list) else [paths]:
                expected[kind, path.relative_to(options.root).as_posix()] += 1
        else:
            expected[kind, name] += 1
    actual = Counter((item.kind, item.name) for item in results)
    for item in results:
        if item.exit_code == 0 and (item.report or {}).get("module") != item.name:
            errors.append(f"{item.name}: missing or mismatched report")
    if expected != actual:
        errors.append(f"missing results {dict(expected - actual)}, unexpected results {dict(actual - expected)}")
    if errors:
        raise RuntimeError("Test pool incomplete: " + " | ".join(errors))
    return results, timeline


def run_one(kind, name, test_path, options: RunOptions, process_times: dict) -> TaskResult | list[TaskResult] | None:
    """Frontend shards and isolated modules run in their own process; None for the rest."""
    if kind == "frontend":
        assert test_path is not None and options.node_executable is not None
        files = test_path if isinstance(test_path, list) else [test_path]
        results_path = options.data_root / "_reports" / f"{name.replace('/', '_').replace(' ', '_')}.jsonl"
        exit_code, output, duration = run_frontend_shard(
            node_executable=options.node_executable, root=options.root, files=files, results_path=results_path,
            **({"case_file": options.case_file} if options.case_file else {}),
        )
        process_times["process_s"] = round(duration, 6)
        import_only = options.case_file and json.loads(options.case_file.read_bytes())[name] == []
        return frontend_shard_results(options.root, files, results_path, exit_code, output, duration,
                                      import_only=import_only)
    if name in options.isolated or not options.serve:
        module, exit_code, output, data_dir, duration = run_module_timed(
            python_executable=options.python_executable,
            root=options.root,
            module=name,
            data_dir=options.data_dir(name),
            backend_jobs=options.jobs,
            case_file=options.case_file,
        )
        process_times["process_s"] = round(duration, 6)
        report = read_module_report(module_report_path(Path(data_dir)))
        if report is None and exit_code == 0:
            exit_code = 1
            output += "\nThe test worker wrote no report."
        return TaskResult(module, kind, exit_code, output, duration, data_dir, report)
    return None


# The longest cache path is the data folder plus this many characters; a test
# keeps it equal to backend/app/services/data_path_length.cache_path_tail_units().
# It is a constant so the runner need not import the app (which creates folders).
CACHE_PATH_TAIL_CHARS = 185
WINDOWS_MAX_PATH_CHARS = 259


def default_data_root(root: Path, modules: list[str]) -> Path:
    """``.test-cellxplorer`` in the checkout, or a short temp folder when that is too deep.

    Each module gets ``<data root>/<module>``. In a checkout nested deep enough
    (a worktree under ``.claude/worktrees``, say) its cache paths pass the
    Windows path limit and tests fail with "file not found". The temp folder
    also gives each module a short folder name (``module_data_name``).
    """
    preferred = root / ".test-cellxplorer"
    longest_module = max((len(name.replace(".", "-")) for name in modules), default=0)
    longest = len(os.path.abspath(preferred)) + 1 + longest_module + CACHE_PATH_TAIL_CHARS
    if longest <= WINDOWS_MAX_PATH_CHARS:
        return preferred
    digest = hashlib.sha256(os.path.abspath(root).casefold().encode("utf-8")).hexdigest()[:8]
    return Path(tempfile.gettempdir()) / f"cxt-{digest}"


def module_data_name(module: str, *, short: bool) -> str:
    """A module's data folder name: its dotted name, or 8 hex characters under a temp root.

    A test may nest its own folder (``mkdtemp``) under its module's data folder,
    and ``%TEMP%`` already takes ~35 characters, so full module names would not fit.
    """
    if not short:
        return module.replace(".", "-")
    return "m" + hashlib.sha256(module.encode("utf-8")).hexdigest()[:8]


def main(argv: list[str] | None = None, *, root: Path | None = None, case_file: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--jobs",
        type=int,
        default=default_jobs(),
        help="Maximum parallel backend/frontend test tasks (default: min(16, CPU count)).",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help="Base directory for per-module CELLXPLORER_DATA folders.",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python executable used to run backend unittest modules.",
    )
    parser.add_argument(
        "--node",
        default=None,
        help="Node executable used to run frontend policy files (default: PATH).",
    )
    parser.add_argument(
        "--skip-frontend-tests",
        action="store_true",
        help="Run only the backend suite for an explicit diagnostic.",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help=f"Timing report path (default: {REPORT_FILE.as_posix()} in the checkout).",
    )
    parser.add_argument(
        "--coverage",
        type=Path,
        default=None,
        help="Measure line coverage of backend/app and write a per-file JSON summary here.",
    )
    parser.add_argument(
        "--isolation",
        choices=("process", "worker"),
        default="worker",
        help=(
            "worker (default): long-lived workers that import the app once and run many "
            "modules (modules with ISOLATED_PROCESS = True still get their own process); "
            "process: a new Python for every backend module, as before Spec 134."
        ),
    )
    parser.add_argument(
        "--process-per-module",
        action="store_const",
        const="process",
        dest="isolation",
        help="Same as --isolation process.",
    )
    parser.add_argument(
        "modules",
        nargs="*",
        help="Backend modules to run (tests.test_x or a file path); default: all.",
    )
    args = parser.parse_args(argv)
    args.case_file = case_file
    if case_file and not args.modules:
        parser.error("Case filters require explicit modules")
    # The local merge checker runs this same measurement code against two
    # separate checkouts, each with its own workers, tests and application.
    root = root or repo_root()
    if args.modules:
        return _run(args, root)
    # The whole suite: one at a time on this machine (Spec 134 Part H).
    with preflight_lock(root):
        return _run(args, root)


def _run(args: argparse.Namespace, root: Path) -> int:
    selected_backend, selected_frontend = split_selection(root, args.modules)
    modules = discover_test_modules(root / "tests")
    if args.modules:
        unknown = sorted(set(selected_backend) - set(modules))
        if unknown:
            print(f"Unknown test modules: {', '.join(unknown)}", file=sys.stderr)
            return 1
        modules = selected_backend
    if not modules and not selected_frontend:
        print("No backend test modules found.", file=sys.stderr)
        return 1

    frontend_files = []
    if args.modules:
        frontend_files = selected_frontend
    elif not args.skip_frontend_tests:
        frontend_files = discover_frontend_test_files(root / "frontend" / "tests")
        if not frontend_files:
            print("No frontend policy test files found.", file=sys.stderr)
            return 1
    elif discover_frontend_test_files(root / "frontend" / "tests"):
        print(FRONTEND_POLICY_SKIP_MESSAGE)

    node_executable = args.node or shutil.which("node")
    if frontend_files and node_executable is None:
        print("Node.js is not available on PATH.", file=sys.stderr)
        return 1

    if args.data_root is not None:
        data_root = args.data_root
    elif os.environ.get("CELLXPLORER_DATA"):
        data_root = Path(os.environ["CELLXPLORER_DATA"])
    else:
        data_root = default_data_root(root, modules)
    short_names = data_root.parent != root and data_root.name.startswith("cxt-")
    if short_names:
        print(f"Test data in {data_root}: this checkout is too deep for Windows cache paths.")
    data_root.mkdir(parents=True, exist_ok=True)

    task_count = len(modules) + len(frontend_files)
    jobs = effective_test_jobs(args.jobs, task_count)
    task_specs: list[tuple[str, str, Path | list[Path] | None]] = [
        ("backend", module, None) for module in modules
    ]
    report_path = args.report or root / REPORT_FILE
    estimates_path = history_path(root, report_path, jobs)
    history = read_history(estimates_path)
    last = {key: statistics.median(values) for key, values in history.items()}
    if not last:
        last = previous_durations(report_path)
    budget = load_budget(root)
    if not last:
        # A fresh checkout has no timings. Existing module allowances
        # give a coarse longest-first order without learning from a partial
        # run or changing any deadline. Keep the matrix first on cold starts.
        last = {name: budget.modules[name] / 1000 for name in modules
                if name in budget.modules and name != REFERENCE_MODULE}
        # The private release check launches a second corpus verifier. CI
        # has no recording and therefore no measured exception for it.
        # Place it ahead of unmeasured files only when the corpus is here.
        if PRIVATE_MB_MODULE in modules and has_private_corpus(root):
            last.setdefault(PRIVATE_MB_MODULE, budget.module_ms / 1000)
    # Even on a new checkout the reference matrix must not be queued near the end.
    if REFERENCE_MODULE in modules:
        last.setdefault(REFERENCE_MODULE, math.inf)
    shards = ([[path] for path in frontend_files] if args.case_file else
              frontend_shards(frontend_files, last, jobs, root))
    shard_cost: dict[str, float] = {}
    for number, files in enumerate(shards, start=1):
        label = files[0].relative_to(root).as_posix() if len(files) == 1 else f"frontend shard {number}"
        task_specs.append(("frontend", label, files))
        shard_cost[label] = sum(last.get(path.relative_to(root).as_posix(), 1.0) for path in files)
    if last:
        # An unknown module gets an ordinary cost, ahead of measured near-zero tasks.
        task_specs.sort(key=lambda spec: -shard_cost.get(spec[1], last.get(spec[1], 1.0)))
    print(
        f"Running {len(modules)} backend modules and {len(frontend_files)} frontend test files "
        f"({len(shards)} Node processes) with {jobs} workers (CPU budget {cpu_budget()}, "
        f"NDAX cap {ndax_worker_budget(jobs)})."
    )

    coverage_parts = data_root / "_coverage"
    if args.coverage is not None:
        shutil.rmtree(coverage_parts, ignore_errors=True)
        os.environ["CELLXPLORER_TEST_COVERAGE"] = str(coverage_parts)
    run_started = time.monotonic()
    try:
        # A new directory per invocation, even after an interrupted run.
        # Count creation and removal inside the reported test stage.
        with tempfile.TemporaryDirectory(prefix="cxf-") as fixtures:
            options = RunOptions(
                python_executable=args.python,
                node_executable=node_executable,
                root=root,
                data_root=data_root,
                short_names=short_names,
                jobs=jobs,
                isolated=isolated_modules(root, modules),
                serve=args.isolation == "worker",
                fixture_root=Path(fixtures),
                case_file=args.case_file,
            )
            results, timeline = run_tasks(task_specs, options, on_result=print_result, run_started=run_started)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    _print_slowest(results)
    try:
        write_run_report(report_path, results, wall_s=time.monotonic() - run_started, jobs=jobs, timeline=timeline)
    except OSError as exc:
        print(f"Could not write the timing report: {exc}", file=sys.stderr)
    budget_code = report_budget(
        check_budget(results, budget),
        enforce=os.environ.get("GITHUB_ACTIONS", "").lower() == "true",
    )
    passed = not budget_code and all(item.exit_code == 0 for item in results)
    if args.coverage is not None:
        write_coverage_summary(
            root,
            coverage_parts,
            args.coverage,
            whole_suite=not args.modules and passed,
            module_count=len(modules),
        )
    elif passed and not args.modules and options.serve:
        try:
            write_history(estimates_path, history, results, args.skip_frontend_tests)
        except OSError as exc:
            print(f"Could not update scheduling history: {exc}", file=sys.stderr)

    failures = [result for result in results if result.exit_code != 0]
    if failures:
        print("\nTest task failures:", file=sys.stderr)
        for result in sorted(failures, key=lambda item: item.name):
            print(f"\n=== {result.name} ===", file=sys.stderr)
            if result.output.strip():
                print(result.output.rstrip(), file=sys.stderr)
            else:
                print("(no output)", file=sys.stderr)
        return 1

    if frontend_files:
        print(f"All {len(results)} backend/frontend test files/modules passed.")
    else:
        print(f"All {len(modules)} backend test modules passed.")
    return budget_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nBackend/frontend tests cancelled.", file=sys.stderr)
        raise SystemExit(130) from None
