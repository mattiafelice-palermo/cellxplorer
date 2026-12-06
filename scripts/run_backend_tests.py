#!/usr/bin/env python3
"""Run backend modules and frontend policy files in one bounded test pool."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path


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


def repo_root(start: Path | None = None) -> Path:
    return (start or Path(__file__).resolve()).parents[1]


def discover_test_modules(tests_dir: Path) -> list[str]:
    return sorted(f"tests.{path.stem}" for path in tests_dir.glob("test_*.py"))


def discover_frontend_test_files(tests_dir: Path) -> list[Path]:
    return sorted(tests_dir.glob("*.test.ts"))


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


def run_module(
    *,
    python_executable: str,
    root: Path,
    module: str,
    data_dir: Path,
    backend_jobs: int,
) -> tuple[str, int, str, str]:
    env = os.environ.copy()
    env["CELLXPLORER_DATA"] = str(data_dir)
    env["CELLXPLORER_BACKEND_TEST_PARALLEL"] = "1"
    env["CELLXPLORER_BACKEND_TEST_JOBS"] = str(backend_jobs)
    env["CELLXPLORER_NDAX_MAX_WORKERS"] = str(ndax_worker_budget(backend_jobs))
    try:
        completed = subprocess.run(
            [python_executable, "-m", "unittest", module],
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


def run_frontend_test(
    *,
    node_executable: str,
    root: Path,
    test_path: Path,
) -> tuple[str, int, str, float]:
    label = test_path.relative_to(root).as_posix()
    started = time.monotonic()
    try:
        completed = subprocess.run(
            [node_executable, "--test", str(test_path)],
            cwd=root,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            shell=False,
        )
        output = _merge_output(completed.stdout, completed.stderr)
        exit_code = completed.returncode
    except OSError as exc:
        output = str(exc)
        exit_code = 1
    return label, exit_code, output, time.monotonic() - started


def _print_slowest(results: list[TaskResult]) -> None:
    print("\nSlowest test files/modules:")
    for result in sorted(results, key=lambda item: item.duration, reverse=True)[:10]:
        print(f"{result.duration:5.1f} s  {result.name}")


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


def main(argv: list[str] | None = None) -> int:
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
        help="Skip unchanged frontend policy files after a successful cache hit.",
    )
    args = parser.parse_args(argv)

    root = repo_root()
    modules = discover_test_modules(root / "tests")
    if not modules:
        print("No backend test modules found.", file=sys.stderr)
        return 1

    frontend_files = []
    if not args.skip_frontend_tests:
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
    task_specs: list[tuple[str, str, Path | None]] = [
        ("backend", module, None) for module in modules
    ]
    task_specs.extend(
        (
            "frontend",
            test_path.relative_to(root).as_posix(),
            test_path,
        )
        for test_path in frontend_files
    )
    print(
        f"Running {len(modules)} backend modules and {len(frontend_files)} frontend test files "
        f"with {jobs} workers (CPU budget {cpu_budget()}, "
        f"NDAX cap {ndax_worker_budget(jobs)})."
    )

    results: list[TaskResult] = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {}
        for kind, name, test_path in task_specs:
            if kind == "backend":
                future = pool.submit(
                    run_module_timed,
                    python_executable=args.python,
                    root=root,
                    module=name,
                    data_dir=data_root / module_data_name(name, short=short_names),
                    backend_jobs=jobs,
                )
            else:
                assert test_path is not None
                future = pool.submit(
                    run_frontend_test,
                    node_executable=node_executable,
                    root=root,
                    test_path=test_path,
                )
            futures[future] = (kind, name)

        for future in as_completed(futures):
            kind, _requested_name = futures[future]
            if kind == "backend":
                name, exit_code, output, data_dir, duration = future.result()
                result = TaskResult(name, kind, exit_code, output, duration, data_dir)
            else:
                name, exit_code, output, duration = future.result()
                result = TaskResult(name, kind, exit_code, output, duration)
            results.append(result)
            if result.exit_code == 0:
                print(f"PASS {result.name} ({result.duration:.2f} s)")
            else:
                print(
                    f"FAIL {result.name} (exit {result.exit_code}, {result.duration:.2f} s)",
                    file=sys.stderr,
                )

    _print_slowest(results)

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
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nBackend/frontend tests cancelled.", file=sys.stderr)
        raise SystemExit(130) from None
