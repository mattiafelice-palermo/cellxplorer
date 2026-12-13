"""Selection and deterministic evaluation for the local test cost check."""

from __future__ import annotations

import ast
import json
import math
import re
from pathlib import Path
from statistics import median

from run_backend_tests import BUDGET_FILE, Budget, load_budget

POLICY_FILE = Path("tests/test_cost_policy.json")
DEFAULTS = {"group_ms": 500, "timeout_s": 120, "group_timeout_s": 1200}
REPETITIONS = 5
POLICY_PATHS = {p.as_posix() for p in (BUDGET_FILE, POLICY_FILE)}


class GateError(Exception):
    def __init__(self, message, status="error"):
        super().__init__(message)
        self.status = status


def positive(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
        raise GateError(f"Expected a finite positive limit, got {value!r}")
    return value


def policy(root):
    path = root / POLICY_FILE
    settings = json.loads(path.read_bytes()) if path.exists() else {}
    if not isinstance(settings, dict) or settings.keys() - DEFAULTS.keys():
        raise GateError(f"Invalid keys in {POLICY_FILE}")
    budget = load_budget(root)
    for n in (budget.test_ms, budget.module_ms, *budget.tests.values(), *budget.modules.values()):
        positive(n)
    return budget, {**DEFAULTS, **{k: positive(v) for k, v in settings.items()}}


def policy_changes(old, new, grants):
    """Only trusted base limits and independently approved increases can be used."""
    a, b = old[0], new[0]
    changes = []
    for field in ("test_ms", "module_ms"):
        if getattr(a, field) != getattr(b, field):
            changes.append(field)
    changes.extend(k for k in old[1] if old[1][k] != new[1][k])
    issues = [f"Unapproved policy change: {k}" for k in changes
              if grants.get(("policy", k)) != new[1].get(k, getattr(b, k, None))]
    for kind, before, after, old_limit, new_limit in (
            ("test", a.tests, b.tests, a.for_test, b.for_test),
            ("module", a.modules, b.modules, a.for_module, b.for_module)):
        for name in sorted(before.keys() | after.keys()):
            prior, current = old_limit(name), new_limit(name)
            if current > prior and grants.get((kind, name), 0) < current:
                issues.append(f"Unapproved {kind} limit: {name} ({prior:g} -> {current:g} ms)")
    return issues


def module_name(path):
    if re.fullmatch(r"tests/test_[^/]+\.py", path):
        return "tests." + Path(path).stem
    if re.fullmatch(r"frontend/tests/[^/]+\.test\.ts", path):
        return path
    return None


def _methods(source):
    """Separate test bodies from imports, shared code and class fixtures."""
    tree = ast.parse(source)
    methods = {}
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef):
            shared = []
            for item in cls.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                    key = f"{cls.name}.{item.name}"
                    if key in methods:
                        raise GateError(f"Duplicate test method: {key}")
                    methods[key] = ast.dump(item)
                else:
                    shared.append(item)
            cls.body = shared
    return ast.dump(tree), methods


def _references(source, target, text, methods):
    """Follow a test module, not a production module or a longer method name."""
    token = Path(source).stem  # retain .test in Node imports such as ./plot.test.ts
    pattern = rf"(?<!\w){re.escape(token)}(?!\w)"
    if token not in text or not re.search(pattern, text):
        return False
    if not (source.endswith(".py") and target.endswith(".py")):
        return True
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return True
    # If only test bodies changed, a direct import of an unchanged helper
    # does not depend on them. Keep class imports, aliases of the module,
    # wildcard imports and dynamic references conservative.
    classes = {name.split(".")[-2] for name in methods or ()}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[-1] == token:
                if methods is None or any(a.name == "*" or a.name in classes for a in node.names):
                    return True
            elif any(a.name == token for a in node.names):
                return True
        elif isinstance(node, ast.Import):
            if any(token in a.name.split(".") for a in node.names):
                return True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(pattern, node.value):
                return True
    return False


def select(before, after, changed, focus=()):
    """Keys are test paths. None as scope means every test in that file."""
    available = before.keys() | after.keys()
    if focus:
        selected = {}
        for label in focus:
            q = label.replace("\\", "/")
            matching = [p for p in after if q in (p, module_name(p), Path(p).stem)
                        or q.startswith(module_name(p) + ("." if p.endswith(".py") else "::"))]
            if len(matching) != 1:
                raise GateError(f"Unknown or ambiguous test: {label}", "selection_error")
            path = matching[0]
            if q in (path, module_name(path), Path(path).stem):
                selected[path] = None
            elif selected.setdefault(path, []) is not None:
                selected[path].append(q)
        return selected, ["Advisory selection. Run the containing files and score the requested cases."]

    shared = [p for p in sorted(changed - POLICY_PATHS - available)
              if p.startswith(("tests/", "frontend/tests/", "scripts/test_worker",
                               "scripts/run_backend_tests", "scripts/node_test_reporter",
                               "scripts/preflight_lock"))
              or "fixture" in p.lower() or Path(p).name == "conftest.py"]
    if shared:
        if not after:
            raise GateError("Shared inputs changed but no tests found", "selection_error")
        return dict.fromkeys(sorted(available)), ["Full fallback for shared inputs: " + ", ".join(shared)]
    selected, reasons = {}, []
    for path in sorted(changed & available):
        selected[path] = None
        if path not in after:
            reasons.append(f"Removed test module: {path}")
            continue
        if path.endswith(".py"):
            try:
                old_shared, a = _methods(before.get(path, ""))
                new_shared, b = _methods(after[path])
            except (SyntaxError, ValueError):
                reasons.append(f"Whole module, unable to parse {path}")
                continue
            if path not in before:
                continue
            if old_shared == new_shared and a and b and "load_tests" not in after[path]:
                selected[path] = sorted(f"{module_name(path)}.{key}" for key in a.keys() | b.keys()
                                        if a.get(key) != b.get(key))
            else:
                reasons.append(f"Whole module, shared setup or dynamic cases: {path}")
        else:
            reasons.append(f"Whole Node file: {path}")
    # Re-exported tests and subclasses in another module also depend on a changed file.
    pending = list(selected)
    while pending:
        source = pending.pop()
        for path in sorted(available):
            if path == source or selected.get(path, ()) is None:
                continue
            if any(_references(source, path, files.get(path, ""), selected[source])
                   for files in (before, after)):
                selected[path] = None
                pending.append(path)
                reasons.append(f"{path} references {source}")
    return selected, reasons


def _ms(seconds):
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise GateError("Missing or invalid timing")
    return round(seconds * 1000, 3)


def decode(report, paths):
    """Validate a fresh runner report. A missing file, outcome or duration is never a pass."""
    if report["jobs"] != 1:
        raise GateError("The measurement runner must use one worker")
    expected = {module_name(p) for p in paths}
    modules, tests, shared = {}, {}, {}
    for item in report["modules"]:
        name, data = item["name"], item["report"]
        if name not in expected or name in modules or data["module"] != name:
            raise GateError(f"Unexpected or duplicate module: {name}")
        if item["exit_code"] or data.get("ok") is False:
            raise GateError(f"Tests failed in {name}", "failed")
        rows = data["tests"]
        if not rows or data.get("tests_run", len(rows)) != len(rows):
            raise GateError(f"No complete test results for {name}")
        for test, seconds, outcome in rows:
            if not isinstance(test, str) or not test or test in tests:
                raise GateError(f"Missing or duplicate test ID: {test}")
            if outcome not in ("ok", "skip"):
                raise GateError(f"Test failed: {test}", "failed")
            tests[test] = (name, _ms(seconds), outcome)
        if data.get("frontend"):
            modules[name] = sum(_ms(t[1]) for t in rows)
        else:
            modules[name] = _ms(data["import_s"]) + _ms(data["run_s"])
            shared[name] = _ms(data["import_s"]) + _ms(data["fixture_s"])
    if modules.keys() != expected:
        raise GateError("Missing module results: " + ", ".join(sorted(expected - modules.keys())))
    frontend = {n for n in modules if n.startswith("frontend/")}
    if frontend:
        # Count process start, file imports and shared setup once per Node process.
        events = [e for e in report["timeline"] if e["kind"] == "frontend"]
        if sorted(p for e in events for p in e["files"]) != sorted(frontend):
            raise GateError("Incomplete Node timeline")
        shared["Node startup and fixtures"] = max(0, sum(_ms(e["process_s"]) for e in events)
                                                    - sum(modules[p] for p in frontend))
    return {"tests": tests, "modules": modules, "shared": shared, "wall_ms": _ms(report["wall_s"])}


def _series(values, old=()):
    measured = [round(x, 3) for x in values[1:]]
    if len(measured) != REPETITIONS or (old and len(old) != len(values)):
        raise GateError("Incomplete measurement series")
    duration = median(measured)
    previous = median(old[1:]) if old else 0
    return {"cold_ms": round(values[0], 3), "samples_ms": measured,
            "median_ms": duration, "base_ms": round(previous, 3), "base_samples_ms": list(old[1:]),
            "increase_ms": round(max(0, duration - previous), 3),
            "variable": max(measured) - min(measured) > max(5, duration / 2)}


def _score(row, limit):
    cost = row["median_ms"] * 100 / positive(limit)
    level = next((name for cap, name in ((10, "excellent"), (25, "good"), (50, "acceptable"),
                                         (100, "expensive")) if cost <= cap), "over")
    row.update(limit_ms=limit, score=round(cost, 3), rating=level)


def evaluate(base, candidate, selection, budget: Budget, group_limit, spent=0, grants=None, *, focus=False):
    """Pure scoring. Evidence includes a cold run followed by five observations per side."""
    grants = grants or {}
    scope = {module_name(p): names for p, names in selection.items()}
    for series in (base, candidate):
        if len(series) != REPETITIONS + 1:
            raise GateError("Incomplete measurement series")
        first = series[0]["tests"]
        if any(s["tests"].keys() != first.keys() or
               any(t[::2] != first[k][::2] for k, t in s["tests"].items()) for s in series[1:]):
            raise GateError("Test inventory or outcomes varied between runs")
    old, new = base[0]["tests"], candidate[0]["tests"]
    expanded = []
    if focus:
        missing = {t for names in scope.values() if names for t in names} - new.keys()
        if missing:
            raise GateError("No results for " + ", ".join(sorted(missing)), "selection_error")
    else:
        # A generated or inherited ID may not match the source spelling.
        # In that case include every runtime case in the affected file.
        for module, names in scope.items():
            if names and set(names) - (old.keys() | new.keys()):
                scope[module] = None
                expanded.append(module)
    removed = sorted(old.keys() - new.keys())
    tests, modules, shared, issues = {}, {}, {}, []
    for test, (name, _, outcome) in sorted(new.items()):
        added = test not in old
        affected = (added and not focus) or scope[name] is None or test in scope[name]
        if outcome not in ("ok", "skip"):
            raise GateError(f"Test failed: {test}", "failed")
        if outcome == "skip" and (added or old[test][2] != "skip"):
            issues.append(f"New skip: {test}")
        if not affected:
            continue
        samples = [s["tests"][test][1] for s in candidate]
        prior = [] if added else [s["tests"][test][1] for s in base]
        row = _series(samples, prior)
        row.update(outcome=outcome, change="new" if added else "affected")
        limit = budget.test_ms if added else budget.for_test(test)
        _score(row, grants.get(("test", test), limit))
        tests[test] = row
        if row["rating"] == "over" and outcome != "skip":
            issues.append(f"Test over budget: {test}")
    for field, dest in (("modules", modules), ("shared", shared)):
        for name in sorted(candidate[0][field]):
            row = _series([s[field][name] for s in candidate],
                          [s[field][name] for s in base] if name in base[0][field] else [])
            dest[name] = row
            if field == "modules":
                _score(row, grants.get(("module", name), budget.for_module(name)))
                if row["rating"] == "over":
                    issues.append(f"Module over budget: {name}")
    method_ms = round(sum(t["increase_ms"] for t in tests.values()), 3)
    fixture_ms = round(sum(t["increase_ms"] for t in shared.values()), 3)
    added_ms = round(method_ms + fixture_ms, 3)
    total = round(spent + added_ms, 3)
    if total > group_limit:
        issues.append(f"Spec cost {total:g} ms exceeds {group_limit:g} ms")
    group = _series([s["wall_ms"] for s in candidate], [s["wall_ms"] for s in base])
    group.update(test_increase_ms=method_ms, fixture_increase_ms=fixture_ms,
                 added_ms=added_ms, spent_ms=spent, cumulative_ms=total, limit_ms=group_limit)
    warnings = [f"Expensive {name}: {row['score']:g}% of budget" for name, row in tests.items()
                if row["rating"] == "expensive"]
    return dict(tests=tests, modules=modules, shared=shared, removed=removed, group=group,
                expanded=expanded, warnings=warnings, issues=issues)
