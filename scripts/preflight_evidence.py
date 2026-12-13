"""Local routine preflight, anchored to one successful full run (Spec 134).

The full gate is the only writer of new evidence. Routine checks never extend
its scope. All backend application code, shared helpers, tools, fixtures and
private recordings must match. Only frontend edits and changes to individual
test modules have narrower rules. No result or source path leaves this checkout.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

if __package__:
    from .docs_only_changes import is_docs_path
else:
    from docs_only_changes import is_docs_path

STORE = Path(".test-cellxplorer") / "preflight-evidence.json"
ROUTINE_REPORT = STORE.with_name("routine-report.json")
PRIVATE = (".local-regression/parser-corpus", ".local-regression/time-capacity/cell-41", "data/maccor-audit")
# The committed golden calculations, approval mutations, real MB recording,
# continuation and every Python consumer of the editable UI run even on a hit.
ALWAYS = frozenset({
    "test_golden_analysis", "test_golden_approval_checkpoints", "test_reference_assets",
    "test_calc_and_cache", "test_private_mb_release", "test_continued_import_recordings",
    "test_app_channels", "test_updater_configuration", "test_mcp_cycles_completion",
    "test_mcp_figure_style", "test_mcp_question_set", "test_symlink_handling",
})
MATRIX = "test_time_capacity_reference"
# The private matrix runs a Node renderer outside the frontend test pool.
# Keep its local imports in the shared key. A repository test checks the closure.
EDITOR = "frontend/src/features/analyses/editor/"
MATRIX_UI = {
    "frontend/src/api.ts",
    EDITOR + "families/time-capacity/timeCapacityShadeTraces.ts",
    EDITOR + "plotting/seriesShades.ts",
    EDITOR + "plotting/seriesShadeRamp.ts",
    EDITOR + "policies/voltageChannelPolicy.ts",
}


def _digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _raise(error):
    raise error


def _tree(folder: Path) -> str:
    # Path.rglob silently skips inaccessible subtrees. An absent collection
    # and a present but empty collection give different identities.
    try:
        folder.stat()
    except FileNotFoundError:
        return "absent"
    files = {}
    for parent, directories, names in os.walk(folder, onerror=_raise):
        for name in directories:
            child = Path(parent) / name
            if child.is_symlink() or child.is_junction():
                raise OSError("Unverified input directory")
        for name in names:
            path = Path(parent) / name
            files[path.relative_to(folder).as_posix()] = _file(path)
    return _digest(files)


def _reference_inputs(root: Path) -> list[str]:
    # Git ignores several instrument formats. Include every fixture byte,
    # even if it is untracked, and reject manifests that point outside the
    # hashed trees. A custom layout can still run the complete suite.
    fixtures = root / "tests/fixtures"
    for folder, group, key in (
        (fixtures / "golden_analysis", "sources", "binary_path"),
        (root / "data/maccor-audit", "cases", "local_path"),
        (root / ".local-regression/time-capacity/cell-41", "sources", "filename"),
    ):
        try:
            manifest = (folder / "manifest.json").read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            continue
        base = folder.resolve()
        for item in json.loads(manifest)[group]:
            if not (folder / item[key]).resolve(strict=True).is_relative_to(base):
                raise ValueError("Reference outside verified collection")
    return [_tree(fixtures), *(_tree(root / folder) for folder in PRIVATE)]


def build_output(root: Path) -> str | None:
    dist = root / "frontend/dist"
    return _tree(dist) if (dist / "index.html").is_file() else None


def _runtime(root: Path) -> str:
    packages = sorted((d.name, d.version, hashlib.sha256((d.read_text("RECORD") or "").encode()).hexdigest())
                      for d in metadata.distributions())
    tools = {}
    for name in ("node", "npm", "cargo", "rustc", "powershell", "pwsh", "git"):
        executable = shutil.which(name)
        if executable:
            stat = Path(executable).stat()
            tools[name] = (executable, stat.st_size, stat.st_mtime_ns)
    env = {k: v for k, v in os.environ.items()
           if k.startswith(("CELLXPLORER_", "PYTHON", "VITE_", "CARGO_", "RUST"))
           or k in {"PATH", "NODE_PATH", "NODE_OPTIONS", "NODE_ENV", "TZ", "LANG", "LC_ALL",
                    "VIRTUAL_ENV", "CONDA_PREFIX"}}
    return _digest([str(root.resolve()), sys.executable, sys.version, sys.platform, sys.flags,
                    packages, tools, env, _file(root / "frontend/node_modules/.package-lock.json")])


def _inventory(root: Path) -> set[str]:
    # Hash working bytes, including staged, unstaged and untracked code. These
    # two untracked scratch directories can hold entire unrelated checkouts.
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
         "--exclude=/tmp/", "--exclude=/.worktrees/"],
        cwd=root, capture_output=True, check=True,
    )
    if result.stderr:
        raise OSError("Incomplete input inventory")
    names = {name.decode("utf-8") for name in result.stdout.split(b"\0") if name}
    if not {"scripts/preflight.py", "backend/app/config.py", "tests/test_golden_analysis.py"} <= names:
        raise ValueError("Incomplete checkout")
    return names


@dataclass(frozen=True)
class Inputs:
    shared: str
    ui: str
    tests: dict[str, str]


def snapshot(root: Path) -> Inputs:
    names = _inventory(root)
    shared = {}
    ui = {}
    tests = {}
    for name in sorted(names):
        if (name.startswith("docs/") or "/" not in name) and is_docs_path(name):
            continue
        path = root / name
        if name.startswith("tests/") and name.count("/") == 1 and path.match("test_*.py"):
            tests[path.stem] = _file(path)
        elif name.startswith(("frontend/src/", "frontend/tests/")) and name not in MATRIX_UI:
            ui[name] = _file(path)
        else:
            shared[name] = _file(path)
    if tests.keys() != {p.stem for p in (root / "tests").glob("test_*.py")}:
        raise ValueError("Test discovery differs from checkout inventory")
    if not MATRIX_UI <= names:
        raise ValueError("Renderer input inventory incomplete")
    return Inputs(_digest([shared, _runtime(root), _reference_inputs(root)]), _digest(ui), tests)


def read_baseline(root: Path) -> Inputs | None:
    try:
        data = json.loads((root / STORE).read_bytes())
        payload = data["full"]
        if data["sha256"] != _digest(payload):
            return None
        baseline = Inputs(**payload)
        if not isinstance(baseline.tests, dict):
            return None
        return baseline
    except (OSError, ValueError, TypeError, KeyError):
        return None


def publish(root: Path, inputs: Inputs) -> None:
    path = root / STORE
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = vars(inputs)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(json.dumps({"full": payload, "sha256": _digest(payload)}).encode())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def select(root: Path, previous: Inputs | None, current: Inputs) -> tuple[list[str] | None, str]:
    """None always means a fresh full run, including the private matrix."""
    if previous is None:
        return None, "no verified full run"
    if previous.shared != current.shared:
        return None, "shared code, tools, fixtures or reference inputs changed"
    tests = current.tests
    if previous.tests.keys() != tests.keys() or not (ALWAYS | {MATRIX}) <= tests.keys():
        return None, "backend test inventory changed"

    changed = {name for name in tests if previous.tests[name] != tests[name]}
    selected = set(ALWAYS)
    if current.ui != previous.ui or changed:
        sources = {name: (root / "tests" / f"{name}.py").read_text(encoding="utf-8") for name in tests}
    if current.ui != previous.ui:
        # Also include Python tests that directly reference the frontend
        # tree or TS files, including newly added consumers.
        for name, source in sources.items():
            if re.search(r"""['"](?:\./)?frontend(?:/|['"])|\.tsx?['"]""", source):
                selected.add(name)
    if changed:
        # Some modules import and even subclass other tests. Follow all
        # mentions, including bare imports, dotted names and strings.
        selected.update({"test_multi_source_regression", "test_docs_only_changes"})
        dependencies = {name: set(re.findall(r"\btest_\w+", src)) for name, src in sources.items()}
        while more := {name for name, uses in dependencies.items() if uses & changed} - changed:
            changed.update(more)
        selected.update(changed)
    if not selected < tests.keys():
        return None, "shared or reference test dependencies changed"
    return sorted("tests." + name for name in selected), "verified against the last full run"


def merge_receipt(root):
    """Only an explicit full preflight of a clean commit can satisfy a local merge."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, timeout=15, stderr=subprocess.DEVNULL,
                                       encoding="utf-8").strip()
    try:
        common, base, head = git("rev-parse", "--path-format=absolute", "--git-common-dir",
                                 "refs/heads/main", "HEAD").splitlines()
        state = Path(common) / "cellxplorer-merge"
        if not (state / "installed.json").is_file() or git("status", "--porcelain"):
            return None
        return state / "full" / f"{base}-{head}.json"
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


@dataclass(frozen=True)
class Check:
    before: Inputs
    previous: Inputs | None
    modules: list[str] | None
    run_id: str
    receipt: Path | None = None

    def finish(self, root: Path, frontend: list[str]) -> None:
        """Only a successful full run can certify new inputs."""
        backend = self.modules or ["tests." + name for name in self.before.tests]
        report = ROUTINE_REPORT if self.modules else STORE.with_name("test-report.json")
        data = json.loads((root / report).read_bytes())
        expected = set(backend + frontend)
        if not isinstance(data, dict) or data.get("preflight_run") != self.run_id or len(data["modules"]) != len(expected):
            raise ValueError("Missing or stale test report")
        hashes = self.before.tests.copy()
        for result in data["modules"]:
            name = result["name"]
            detail = result["report"]
            if (name not in expected or result["exit_code"] != 0 or detail["module"] != name
                    or not detail["tests"] or detail.get("leaks") or not detail.get("ok", True)):
                raise ValueError("Incomplete test evidence")
            expected.remove(name)
            for _, _, outcome in detail["tests"]:
                if outcome not in ("ok", "skip"):
                    raise ValueError("Unsuccessful check")
                if outcome == "skip" and name.startswith("tests.") and name[6:] not in ALWAYS:
                    # A skipped check is never credited as a verified pass.
                    hashes[name.removeprefix("tests.")] = ""
        if self.before != snapshot(root):
            raise ValueError("Preflight inputs changed during verification")
        if self.modules is None:
            publish(root, Inputs(self.before.shared, self.before.ui, hashes))
            if self.receipt and self.receipt == merge_receipt(root):
                # The shared checker needs only module evidence. A routine run
                # never writes this file and cannot stand in for review.
                self.receipt.parent.mkdir(parents=True, exist_ok=True)
                payload = dict(pair=self.receipt.stem, run=self.run_id, modules=data["modules"])
                with tempfile.NamedTemporaryFile(dir=self.receipt.parent, delete=False) as handle:
                    handle.write(json.dumps(dict(payload=payload, sha256=_digest(payload))).encode())
                os.replace(handle.name, self.receipt)
        else:
            assert self.previous is not None
            publish(root, self.previous)


def begin(root: Path, *, full: bool) -> Check | None:
    """Called under the machine lock. An interrupted or failed run leaves no green proof."""
    if os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        return None
    receipt = merge_receipt(root) if full else None
    if receipt:
        receipt.unlink(missing_ok=True)
    previous = None if full else read_baseline(root)
    (root / STORE).unlink(missing_ok=True)
    if any(os.environ.get(key) for key in (
        "CELLXPLORER_PRIVATE_CORPUS", "CELLXPLORER_REFERENCE_CHAIN",
        "CELLXPLORER_REFERENCE_REPORT", "CELLXPLORER_REFERENCE_PNG_MANIFEST",
    )):
        print("Custom reference configuration. Running all checks.")
        return None
    started = time.monotonic()
    try:
        current = snapshot(root)
        modules, why = select(root, previous, current)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        print(f"Input verification unavailable ({type(error).__name__}). Running all checks.")
        return None
    if modules is None:
        print("Fresh full preflight requested." if full else f"Full preflight because {why}.")
    else:
        print(f"Routine preflight. {len(modules)} backend modules run fresh, "
              f"{len(current.tests) - len(modules)} {why}. All frontend tests run fresh.")
        matrix = "fresh" if "tests." + MATRIX in modules else "reused"
        print(f"Golden calculations and approval checks: fresh. Time/Capacity reference matrix: {matrix}.")
    print(f"Input verification: {time.monotonic() - started:.2f} s")
    return Check(current, previous, modules, uuid.uuid4().hex, receipt)
