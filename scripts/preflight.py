#!/usr/bin/env python3
"""Run the canonical CellXplorer local verification checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preflight_lock import preflight_lock  # noqa: E402
import preflight_evidence  # noqa: E402


RunCommand = Callable[[list[str], Path, dict[str, str]], int]

PREFLIGHT_CACHE_FILE = ".preflight-cache.json"
SKIP_FRONTEND_BUILD_MESSAGE = (
    "SKIP: frontend build (unchanged since last successful run)"
)


@dataclass(frozen=True)
class Stage:
    number: int
    name: str
    command: list[str] | None = None
    skipped: bool = False
    cwd: Path | None = None


def repo_root(start: Path | None = None) -> Path:
    return (start or Path(__file__).resolve()).parents[1]


def preflight_cpu_budget() -> int:
    raw = os.environ.get("CELLXPLORER_PREFLIGHT_CPU_BUDGET")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return os.cpu_count() or 4


def default_backend_jobs() -> int:
    # Leave headroom for the real process pools and servers. An explicit
    # CELLXPLORER_PREFLIGHT_JOBS still takes precedence within the CPU budget.
    return max(1, min(12, preflight_cpu_budget()))


def discover_frontend_test_files(root: Path) -> list[Path]:
    return sorted((root / "frontend" / "tests").glob("*.test.ts"))


def find_node_executable() -> str | None:
    return shutil.which("node")


def find_npm_executable() -> str | None:
    for name in ("npm", "npm.cmd"):
        path = shutil.which(name)
        if path:
            return path
    return None


def cache_disabled(*, no_cache: bool) -> bool:
    if no_cache:
        return True
    env = os.environ.get("CELLXPLORER_PREFLIGHT_NO_CACHE", "").strip().lower()
    return env in {"1", "true", "yes", "on"}


def iter_frontend_build_inputs(root: Path) -> Iterable[Path]:
    explicit = [
        root / "frontend" / "index.html",
        root / "frontend" / "package.json",
        root / "frontend" / "package-lock.json",
        root / "frontend" / "vite.config.ts",
        root / "frontend" / "tsconfig.json",
        root / "scripts" / "preflight.py",
    ]
    for path in explicit:
        if path.is_file():
            yield path
    src_root = root / "frontend" / "src"
    if src_root.is_dir():
        for path in sorted(src_root.rglob("*")):
            if path.is_file():
                yield path
    public_root = root / "frontend" / "public"
    if public_root.is_dir():
        for path in sorted(public_root.rglob("*")):
            if path.is_file():
                yield path
    vendor_root = root / "frontend" / "vendor"
    if vendor_root.is_dir():
        for path in sorted(vendor_root.rglob("*")):
            if path.is_file():
                yield path


def iter_frontend_policy_inputs(root: Path) -> Iterable[Path]:
    explicit = [
        root / "frontend" / "package.json",
        root / "frontend" / "package-lock.json",
        root / "frontend" / "tsconfig.json",
        root / "scripts" / "preflight.py",
        root / "scripts" / "run_backend_tests.py",
        root / "scripts" / "tabler_subset.mjs",
        root / "scripts" / "verify_tabler_subset.mjs",
    ]
    for path in explicit:
        if path.is_file():
            yield path
    for directory in (
        root / "frontend" / "src",
        root / "frontend" / "tests",
        root / "frontend" / "vendor",
    ):
        if directory.is_dir():
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    yield path


def frontend_toolchain_fingerprint(root: Path) -> str:
    parts: list[str] = []
    node_executable = find_node_executable()
    if node_executable:
        try:
            completed = subprocess.run(
                [node_executable, "--version"],
                capture_output=True,
                text=True,
                check=False,
                shell=False,
            )
            if completed.stdout.strip():
                parts.append(f"node={completed.stdout.strip()}")
        except OSError:
            parts.append("node=unavailable")

    installed_lock = root / "frontend" / "node_modules" / ".package-lock.json"
    if installed_lock.is_file():
        parts.append(f"installed-lock={hashlib.sha256(installed_lock.read_bytes()).hexdigest()}")

    for package in ("typescript", "vite"):
        package_json = root / "frontend" / "node_modules" / package / "package.json"
        if package_json.is_file():
            try:
                version = json.loads(package_json.read_text(encoding="utf-8")).get("version")
            except (OSError, json.JSONDecodeError):
                version = None
            if isinstance(version, str) and version:
                parts.append(f"{package}={version}")
    return "\n".join(parts)


def frontend_build_input_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in iter_frontend_build_inputs(root):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(relative)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    toolchain = frontend_toolchain_fingerprint(root)
    if toolchain:
        digest.update(b"toolchain\0")
        digest.update(toolchain.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def frontend_policy_input_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in iter_frontend_policy_inputs(root):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(relative)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    toolchain = frontend_toolchain_fingerprint(root)
    if toolchain:
        digest.update(b"toolchain\0")
        digest.update(toolchain.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def read_preflight_cache(root: Path) -> dict[str, object] | None:
    path = root / PREFLIGHT_CACHE_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def write_preflight_cache(
    root: Path,
    *,
    frontend_hash: str,
    passed: bool,
    frontend_policy_hash: str | None = None,
    output_hash: str | None = None,
) -> None:
    path = root / PREFLIGHT_CACHE_FILE
    payload: dict[str, object] = {}
    payload.update(
        {
            "frontend_build_hash": frontend_hash,
            "frontend_output_hash": output_hash,
            "frontend_policy_test_hash": frontend_policy_hash
            or frontend_policy_input_hash(root),
            "last_run_passed": passed,
        }
    )
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def should_skip_frontend_build(root: Path, *, no_cache: bool) -> bool:
    if cache_disabled(no_cache=no_cache):
        return False
    cache = read_preflight_cache(root)
    if not cache:
        return False
    if cache.get("last_run_passed") is not True:
        return False
    cached_hash = cache.get("frontend_build_hash")
    if not isinstance(cached_hash, str) or not cached_hash:
        return False
    return cached_hash == frontend_build_input_hash(root)


def validate_python_version() -> str | None:
    if sys.version_info < (3, 12):
        current = ".".join(str(part) for part in sys.version_info[:3])
        return f"Python 3.12 or newer is required (found {current})."
    return None


def validate_prerequisites(
    root: Path,
    *,
    node_executable: str | None = None,
    npm_executable: str | None = None,
) -> str | None:
    if error := validate_python_version():
        return error
    if node_executable is None:
        node_executable = find_node_executable()
    if node_executable is None:
        return "Node.js is not available on PATH."
    if npm_executable is None:
        npm_executable = find_npm_executable()
    if npm_executable is None:
        return "npm is not available on PATH."
    if not (root / "frontend" / "node_modules").is_dir():
        return (
            "Frontend dependencies are not installed.\n"
            "Run: npm --prefix frontend ci"
        )
    if not discover_frontend_test_files(root):
        return "No frontend policy tests were found in frontend/tests/*.test.ts."
    return None


def npm_exec_command(
    npm_executable: str,
    *args: str,
) -> list[str]:
    # Frontend stages already run with frontend/ as their working directory.
    # Keeping a relative --prefix frontend here makes npm resolve
    # frontend/frontend and fail on a clean no-cache preflight.
    return [npm_executable, "exec", "--", *args]


def build_stages(
    root: Path,
    *,
    python_executable: str | None = None,
    node_executable: str | None = None,
    npm_executable: str | None = None,
    backend_jobs: int | None = None,
    skip_frontend_build: bool = False,
    fresh_modules: list[str] | None = None,
) -> list[Stage]:
    python_executable = python_executable or sys.executable
    node_executable = node_executable or find_node_executable()
    npm_executable = npm_executable or find_npm_executable()
    if node_executable is None or npm_executable is None:
        raise RuntimeError("Node.js and npm must be available to build preflight stages.")

    jobs = backend_jobs if backend_jobs is not None else default_backend_jobs()
    test_command = [
        python_executable,
        str(root / "scripts" / "run_backend_tests.py"),
        "--jobs",
        str(jobs),
        "--node",
        node_executable,
    ]
    if fresh_modules is not None:
        # A partial report must not displace full scheduling or timing evidence.
        test_command.extend(["--report", str(root / preflight_evidence.ROUTINE_REPORT), *fresh_modules])
        test_command.extend(p.relative_to(root).as_posix() for p in discover_frontend_test_files(root))

    stages = [
        Stage(
            1,
            "Version consistency",
            [
                python_executable,
                str(root / "scripts" / "check_versions.py"),
            ],
        ),
        Stage(
            2,
            f"Backend + frontend tests ({jobs} workers)",
            test_command,
        ),
        Stage(
            3,
            "Frontend type check",
            npm_exec_command(npm_executable, "tsc", "-b"),
            skipped=skip_frontend_build,
            cwd=root / "frontend",
        ),
        Stage(
            4,
            "Frontend production bundle",
            npm_exec_command(npm_executable, "vite", "build"),
            skipped=skip_frontend_build,
            cwd=root / "frontend",
        ),
    ]
    return stages


def default_run_command(command: list[str], cwd: Path, env: dict[str, str]) -> int:
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        shell=False,
    )
    return completed.returncode


def run_stage(
    stage: Stage,
    *,
    stage_count: int,
    root: Path,
    env: dict[str, str],
    run_command: RunCommand,
) -> tuple[Stage, int, float]:
    print(f"[{stage.number}/{stage_count}] {stage.name}")
    if stage.skipped:
        print(SKIP_FRONTEND_BUILD_MESSAGE)
        print(f"PASS: {stage.name} (skipped, 0.00 s)")
        return stage, 0, 0.0
    if stage.command is None:
        raise RuntimeError(f"Stage {stage.name!r} has no command.")
    started = time.monotonic()
    try:
        exit_code = run_command(stage.command, stage.cwd or root, env)
    except KeyboardInterrupt:
        raise
    duration = time.monotonic() - started
    if exit_code != 0:
        print(
            f"FAIL: {stage.name} exited with code {exit_code} ({duration:.2f} s)",
            file=sys.stderr,
        )
    else:
        print(f"PASS: {stage.name} ({duration:.2f} s)")
    return stage, exit_code, duration


def print_preflight_timings(
    stage_timings: list[tuple[Stage, float]],
    *,
    started: float,
) -> None:
    print("\nPreflight timings:")
    for stage, duration in sorted(stage_timings, key=lambda item: item[0].number):
        print(f"{stage.name}: {duration:.2f} s")
    print(f"Total preflight wall time: {time.monotonic() - started:.2f} s")


# --- Quick mode (Spec 134 Part H.3) -------------------------------------------

# A change under any of these runs every backend module: they shape every test.
QUICK_RUN_EVERYTHING = (
    "backend/app/models.py",
    "backend/app/config.py",
    "backend/app/db.py",
    "backend/app/main.py",
    "backend/app/migrations/",
    "backend/requirements",
    "scripts/run_backend_tests.py",
    "scripts/test_worker.py",
    "scripts/test_worker_state.py",
    "scripts/preflight",
    "package.json",
    "package-lock.json",
)
TEST_MAP_HINT = (
    "build it with a passing whole-suite run: python scripts\\run_backend_tests.py --coverage "
    ".test-cellxplorer\\coverage.json"
)


@dataclass(frozen=True)
class QuickSelection:
    """What a quick preflight runs; ``modules`` None means every backend module."""

    modules: list[str] | None
    frontend: bool
    reasons: tuple[str, ...]


def changed_files(root: Path, *, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> list[str]:
    """Files changed since this branch left ``main``, plus uncommitted and new files."""

    def git(*args: str) -> list[str]:
        completed = run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            return []
        return [line.strip() for line in completed.stdout.splitlines() if line.strip()]

    base = next(iter(git("merge-base", "HEAD", "main") or git("merge-base", "HEAD", "origin/main")), "")
    found: set[str] = set()
    if base:
        found.update(git("diff", "--name-only", base, "HEAD"))
    found.update(git("diff", "--name-only", "HEAD"))
    found.update(git("ls-files", "--others", "--exclude-standard"))
    return sorted(path.replace("\\", "/") for path in found)


def read_test_map(root: Path) -> dict[str, list[str]] | None:
    try:
        data = json.loads((root / ".test-cellxplorer" / "test-map.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("complete") is not True:
        return None  # a targeted coverage run's map would skip most modules
    files = data.get("files")
    return files if isinstance(files, dict) else None


def _naming_modules(word: str, sources: dict[str, str]) -> set[str]:
    """Test modules whose source names ``word`` (a file name or a script's module name)."""
    pattern = re.compile(r"(?<![\w.])" + re.escape(word) + r"(?![\w])")
    return {module for module, text in sources.items() if pattern.search(text)}


def quick_selection(
    changed: Iterable[str],
    test_map: dict[str, list[str]] | None,
    *,
    test_modules: set[str],
    test_sources: dict[str, str] | None = None,
    script_sources: dict[str, str] | None = None,
) -> QuickSelection:
    """The modules the changed files need; any doubt runs everything.

    ``test_sources`` and ``script_sources`` map test modules and script names to
    their text: a file the map does not cover runs every test module that names
    it, or names a script that names it.
    """
    from docs_only_changes import is_docs_path  # noqa: PLC0415 - lives beside this script

    test_sources = test_sources or {}
    script_sources = script_sources or {}
    modules: set[str] = set()
    frontend = False
    everything: list[str] = []
    for path in changed:
        if is_docs_path(path):
            continue
        name = path.rsplit("/", 1)[-1]
        if path.startswith("frontend/"):
            frontend = True
            # Backend tests also read frontend files (explainers, style groups, the bundle).
            modules.update(_naming_modules("frontend", test_sources))
            continue
        if path.startswith(QUICK_RUN_EVERYTHING):
            everything.append(f"{path} shapes every test")
            continue
        if path.startswith("tests/"):
            if path.count("/") == 1 and name.startswith("test_") and name.endswith(".py"):
                module = f"tests.{name[:-3]}"
                if module in test_modules:
                    modules.add(module)
                continue
            everything.append(f"{path} is a shared test helper or fixture")
            continue
        if path.startswith("backend/app/") and path.endswith(".py"):
            if test_map is None:
                everything.append(f"no complete test map; {TEST_MAP_HINT}")
            elif path in test_map:
                modules.update(module for module in test_map[path] if module in test_modules)
            else:
                everything.append(f"{path} is not in the test map")
            continue
        words = {name}
        if path.startswith("scripts/") and path.count("/") == 1 and path.endswith(".py"):
            stem = name[:-3]
            words.add(stem)
            # One level of scripts that use this one.
            words.update(script for script, text in script_sources.items()
                         if script != stem and _naming_modules(stem, {script: text}))
        naming = set().union(*(_naming_modules(word, test_sources) for word in words))
        if naming:
            modules.update(naming)
        else:
            everything.append(f"{path} has no mapped tests")
    if everything:
        return QuickSelection(None, True, tuple(dict.fromkeys(everything)))
    return QuickSelection(sorted(modules), frontend, ())


def run_quick_preflight(
    root: Path | None = None,
    *,
    changed: list[str] | None = None,
    python_executable: str | None = None,
    npm_executable: str | None = None,
    backend_jobs: int | None = None,
    run_command: RunCommand | None = None,
) -> int | None:
    """Type check plus the tests the changed files need; None when everything must run."""
    started = time.monotonic()
    root = root or repo_root()
    run_command = run_command or default_run_command
    python_executable = python_executable or sys.executable
    test_sources = {
        f"tests.{path.stem}": path.read_text(encoding="utf-8", errors="replace")
        for path in (root / "tests").glob("test_*.py")
    }
    script_sources = {
        path.stem: path.read_text(encoding="utf-8", errors="replace")
        for path in (root / "scripts").glob("*.py")
    }
    selection = quick_selection(
        changed if changed is not None else changed_files(root),
        read_test_map(root),
        test_modules=set(test_sources),
        test_sources=test_sources,
        script_sources=script_sources,
    )
    if selection.modules is None:
        print("Quick preflight runs everything:")
        for reason in selection.reasons:
            print(f"- {reason}")
        return None
    npm_executable = npm_executable or find_npm_executable()
    if npm_executable is None:
        print("npm must be available for the quick preflight's type check.", file=sys.stderr)
        return 1
    names = list(selection.modules)
    if selection.frontend:
        names += [str(path.relative_to(root)) for path in discover_frontend_test_files(root)]
    jobs = backend_jobs if backend_jobs is not None else default_backend_jobs()
    stages = [
        Stage(1, "Frontend type check", npm_exec_command(npm_executable, "tsc", "-b"), cwd=root / "frontend"),
    ]
    if names:
        stages.append(
            Stage(
                2,
                f"Tests the change needs ({len(selection.modules)} modules"
                f"{', frontend files' if selection.frontend else ''})",
                [python_executable, str(root / "scripts" / "run_backend_tests.py"), "--jobs", str(jobs), *names],
            )
        )
    print("Quick preflight: " + (", ".join(selection.modules) or "no backend modules"))
    stage_timings: list[tuple[Stage, float]] = []
    failures: list[tuple[Stage, int]] = []
    with tempfile.TemporaryDirectory(prefix="cellxplorer-preflight-") as temp_data_dir:
        env = os.environ.copy()
        env["CELLXPLORER_DATA"] = temp_data_dir
        with ThreadPoolExecutor(max_workers=len(stages)) as pool:
            futures = [
                pool.submit(run_stage, stage, stage_count=len(stages), root=root, env=env, run_command=run_command)
                for stage in stages
            ]
            for future in as_completed(futures):
                stage, exit_code, duration = future.result()
                stage_timings.append((stage, duration))
                if exit_code != 0:
                    failures.append((stage, exit_code))
    print_preflight_timings(stage_timings, started=started)
    if failures:
        print("\nQuick preflight failed.", file=sys.stderr)
        return next(code for _stage, code in failures if code != 0)
    print("QUICK PREFLIGHT PASSED (the full preflight still runs once per finished spec child)")
    return 0


def run_preflight(
    root: Path | None = None,
    *,
    python_executable: str | None = None,
    node_executable: str | None = None,
    npm_executable: str | None = None,
    backend_jobs: int | None = None,
    no_cache: bool = False,
    run_command: RunCommand | None = None,
    verify_inputs: bool = False,
) -> int:
    started = time.monotonic()
    root = root or repo_root()
    run_command = run_command or default_run_command

    if error := validate_prerequisites(
        root,
        node_executable=node_executable,
        npm_executable=npm_executable,
    ):
        print(error, file=sys.stderr)
        print_preflight_timings([], started=started)
        return 1

    check = None
    if verify_inputs:
        check = preflight_evidence.begin(root, full=cache_disabled(no_cache=no_cache))
        # Cold, uncertain, review and CI runs rebuild and execute the whole suite.
        no_cache = check is None or check.modules is None
    skip_frontend_build = should_skip_frontend_build(root, no_cache=no_cache)
    if skip_frontend_build and check:
        output = preflight_evidence.build_output(root)
        skip_frontend_build = bool(output and output == (read_preflight_cache(root) or {}).get("frontend_output_hash"))

    try:
        stages = build_stages(
            root,
            python_executable=python_executable,
            node_executable=node_executable,
            npm_executable=npm_executable,
            backend_jobs=backend_jobs,
            skip_frontend_build=skip_frontend_build,
            fresh_modules=check.modules if check else None,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        print_preflight_timings([], started=started)
        return 1

    stage_count = len(stages)
    stage_timings: list[tuple[Stage, float]] = []

    with tempfile.TemporaryDirectory(prefix="cellxplorer-preflight-") as temp_data_dir:
        env = os.environ.copy()
        env["CELLXPLORER_DATA"] = temp_data_dir
        if check:
            env["CELLXPLORER_PREFLIGHT_RUN_ID"] = check.run_id
        # Vite and the backend test pool run concurrently. Keep an assets mount
        # available while Rolldown replaces the ignored build output, and let
        # the Vite config retain the existing output during this verification
        # wave. Direct/package builds still use Vite's normal clean output.
        (root / "frontend" / "dist" / "assets").mkdir(parents=True, exist_ok=True)
        env["CELLXPLORER_PREFLIGHT_BUILD"] = "1"
        if "CELLXPLORER_PREFLIGHT_CPU_BUDGET" not in env:
            env["CELLXPLORER_PREFLIGHT_CPU_BUDGET"] = str(preflight_cpu_budget())

        version_stage = stages[0]
        try:
            _, version_code, version_duration = run_stage(
                version_stage,
                stage_count=stage_count,
                root=root,
                env=env,
                run_command=run_command,
            )
            stage_timings.append((version_stage, version_duration))
        except KeyboardInterrupt:
            print("\nPreflight cancelled.")
            return 130

        if version_code != 0:
            write_preflight_cache(
                root,
                frontend_hash=frontend_build_input_hash(root),
                frontend_policy_hash=frontend_policy_input_hash(root),
                passed=False,
            )
            print("\nPreflight stopped. Later stages were not run.", file=sys.stderr)
            print_preflight_timings(stage_timings, started=started)
            return version_code if version_code > 0 else 1

        parallel_stages = stages[1:]
        failures: list[tuple[Stage, int]] = []

        print(
            f"Running {len(parallel_stages)} verification stages in parallel "
            f"(shared backend/frontend test pool, frontend type check, frontend bundle)."
        )
        try:
            with ThreadPoolExecutor(max_workers=len(parallel_stages)) as pool:
                futures = {
                    pool.submit(
                        run_stage,
                        stage,
                        stage_count=stage_count,
                        root=root,
                        env=env,
                        run_command=run_command,
                    ): stage
                    for stage in parallel_stages
                }
                for future in as_completed(futures):
                    stage, exit_code, duration = future.result()
                    stage_timings.append((stage, duration))
                    if exit_code != 0:
                        failures.append((stage, exit_code))
        except KeyboardInterrupt:
            print("\nPreflight cancelled.")
            return 130

        cleanup_started = time.monotonic()

    print(f"Preflight temporary data cleanup: {time.monotonic() - cleanup_started:.2f} s")
    write_preflight_cache(
        root,
        frontend_hash=frontend_build_input_hash(root),
        frontend_policy_hash=frontend_policy_input_hash(root),
        output_hash=preflight_evidence.build_output(root) if check and not failures else None,
        passed=not failures,
    )
    if check and not failures:
        try:
            check.finish(root, [p.relative_to(root).as_posix() for p in discover_frontend_test_files(root)])
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            print(f"Preflight evidence could not be verified ({type(error).__name__}). "
                  "Run preflight again with stable inputs.", file=sys.stderr)
            print_preflight_timings(stage_timings, started=started)
            return 1
    print_preflight_timings(stage_timings, started=started)
    if failures:
        print("\nPreflight failed:", file=sys.stderr)
        for stage, exit_code in sorted(failures, key=lambda item: item[0].number):
            print(f"- {stage.name} (exit {exit_code})", file=sys.stderr)
        return next(code for _stage, code in failures if code != 0)
    print("=" * 40)
    print("ROUTINE PREFLIGHT PASSED" if check and check.modules else "PREFLIGHT PASSED")
    print(f"{stage_count}/{stage_count} stages completed successfully")
    print("=" * 40)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--full", "--no-cache", dest="full",
        action="store_true",
        help="Run every test, type check and bundle from scratch for review or CI.",
    )
    modes.add_argument(
        "--quick",
        action="store_true",
        help="Type check plus the test modules mapped to the changed files (Spec 134 Part H.3).",
    )
    args = parser.parse_args(argv)
    jobs = os.environ.get("CELLXPLORER_PREFLIGHT_JOBS")
    backend_jobs = int(jobs) if jobs else None
    ci = bool(os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"))
    if args.quick and not ci and not cache_disabled(no_cache=False):
        # A quick run is a subset, so it does not wait for a full preflight's lock.
        code = run_quick_preflight(backend_jobs=backend_jobs)
        if code is not None:
            return code
    # One full preflight at a time on this machine (Spec 134 Part H); the test
    # runner it starts inherits the lock.
    with preflight_lock(repo_root()):
        return run_preflight(
            backend_jobs=backend_jobs,
            no_cache=args.full or args.quick or ci,
            verify_inputs=True,
        )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nPreflight cancelled.")
        raise SystemExit(130) from None
