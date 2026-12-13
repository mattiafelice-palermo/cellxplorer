"""Selection and deterministic evaluation for the local test cost check."""

from __future__ import annotations

import ast
import json
import math
import re
import subprocess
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


def _python_index(source):
    tree = ast.parse(source)
    tests, helpers, setup = {}, {}, []

    def record(node, owner=None):
        uses = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        if owner:
            uses.update(f"{owner}.{n.attr}" for n in ast.walk(node) if isinstance(n, ast.Attribute)
                        and isinstance(n.value, ast.Name) and n.value.id in ("self", "cls", owner))
        return ast.dump(node), uses

    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            shared = []
            for item in node.body:
                if isinstance(item, functions) and item.name.startswith("test"):
                    key = f"{node.name}.{item.name}"
                    if key in tests:
                        raise GateError(f"Duplicate test method: {key}", "selection_error")
                    body, uses = record(item, node.name)
                    tests[key] = (body, uses | {node.name})
                elif (isinstance(item, functions) and item.name.startswith("_")
                      and not item.name.startswith("__")):
                    helpers[f"{node.name}.{item.name}"] = record(item, node.name)
                else:
                    shared.append(item)
            node.body = shared
            helpers[node.name] = record(node, node.name)
        elif isinstance(node, functions) and node.name not in ("setUpModule", "tearDownModule", "load_tests"):
            helpers[node.name] = record(node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)) and all(a.name != "*" for a in node.names):
            for alias in node.names:
                key = alias.asname or alias.name.split(".")[0]
                origin = getattr(node, "module", None), getattr(node, "level", 0), alias.name
                helpers[key] = (origin, set())
        else:
            setup.append(record(node))
    return dict(tests=tests, helpers=helpers, setup=setup,
                dynamic=any(isinstance(n, functions) and n.name == "load_tests" for n in tree.body))


def _node_indices(root, entries):
    if not entries:
        return {}
    parser = Path(__file__).with_name("test_case_index.cjs")
    proc = subprocess.run(["node", str(parser)], input=json.dumps(entries), cwd=root / "frontend",
                          capture_output=True, timeout=30, encoding="utf-8", errors="replace")
    if proc.returncode:
        raise GateError("Cannot identify Node tests. " + proc.stderr[:500], "selection_error")
    return json.loads(proc.stdout)


def _delta(a, b, dependencies=()):
    """Propagate changed definitions through helper calls and class fixtures."""
    left, right = a["helpers"], b["helpers"]
    changed = {k for k in left.keys() | right.keys() if left.get(k) != right.get(k)}
    changed.update(dependencies)
    while True:
        consumers = {k for side in (left, right) for k, (_, uses) in side.items()
                     if changed.intersection(uses)}
        if consumers <= changed:
            break
        changed.update(consumers)
    global_setup = a["setup"] != b["setup"] or any(
        changed.intersection(uses) for side in (a, b) for _, uses in side["setup"])
    old, new = a["tests"], b["tests"]
    names = {k for k in new if new[k] != old.get(k) or changed.intersection(new[k][1])}
    return names, changed, global_setup


def _consumer_cases(source, path, text):
    """Resolve named Python imports down to the actual fixture users if possible."""
    if not (source.endswith(".py") and path.endswith(".py")):
        return None
    token = Path(source).stem
    bindings = set()
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            direct = (node.module or "").split(".")[-1] == token
            for alias in node.names:
                if direct or alias.name == token:
                    bindings.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if token in alias.name.split("."):
                    bindings.add(alias.asname or alias.name.split(".")[0])
    if not bindings or "*" in bindings:
        return None
    index = _python_index(text)
    names, _, shared = _delta(index, index, bindings)
    if shared or not names:
        return None
    return {f"{module_name(path)}.{key}" for key in names}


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
    doc = ast.get_docstring(tree, clean=False)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[-1] == token:
                if methods is None or any(a.name == "*" or a.name in classes for a in node.names):
                    return True
            elif any(a.name == token for a in node.names):
                alias = next(a.asname or a.name for a in node.names if a.name == token)
                uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == alias]
                attrs = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.value in uses]
                if (methods is None or not uses or len(attrs) != len(uses)
                        or any(n.attr in classes for n in attrs)):
                    return True
        elif isinstance(node, ast.Import):
            if any(token in a.name.split(".") for a in node.names):
                return True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value != doc and re.search(pattern, node.value):
                return True
    return False


def select(before, after, changed, focus=(), *, baseline=None, removed=None, root=None):
    """Return candidate cases and populate their counterparts on the base revision."""
    baseline = {} if baseline is None else baseline
    removed = [] if removed is None else removed
    available = before.keys() | after.keys()
    selected, reasons = {}, []
    if focus:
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
        changed = set(selected)
        reasons.append("Advisory selection of requested tests.")

    shared = [p for p in sorted(changed - POLICY_PATHS - available)
              if p.startswith(("tests/", "frontend/tests/", "scripts/test_worker_state"))
              or "fixture" in p.lower() or Path(p).name == "conftest.py"]
    edited = sorted(changed & available)
    node = [p for p in edited if p.endswith(".ts") and p in before and p in after
            and before[p] != after[p]]
    indices = iter(_node_indices(root or Path(__file__).resolve().parents[1],
                                 [(p, files[p]) for p in node for files in (before, after)]))
    exports = {}
    for path in edited:
        if path not in after:
            removed.append(module_name(path))
            reasons.append(f"Removed test module: {path}")
            continue
        if path not in before or (focus and selected[path] is None):
            selected.setdefault(path, None)
            continue
        if path.endswith(".py"):
            try:
                a, b = _python_index(before[path]), _python_index(after[path])
            except (SyntaxError, ValueError) as exc:
                raise GateError(f"Cannot parse {path}: {exc}", "selection_error") from exc
            prefix = module_name(path) + "."
        elif path in node:
            a, b = next(indices), next(indices)
            prefix = path + "::"
        else:
            selected.setdefault(path, None)
            continue
        old, new = a["tests"], b["tests"]
        names, helpers, global_setup = _delta(a, b)
        removed.extend(prefix + k for k in old.keys() - new.keys())
        if not focus:
            if a.get("dynamic") or b.get("dynamic") or not new:
                raise GateError(f"Cannot identify runtime cases in {path}", "selection_error")
            if global_setup:
                names = set(new)
                reasons.append(f"Shared module setup changed in {path}")
            elif helpers:
                reasons.append(f"Included users of changed helpers or fixtures in {path}")
            if names and path not in selected:
                selected[path] = sorted(prefix + k for k in names)
            exports[path] = None if global_setup else [
                *(prefix + k for k in names), *(prefix + key + ".*" for key in helpers)]
        if selected.get(path):
            prior = [n for n in selected[path] if n.removeprefix(prefix) in old]
            # Empty means import only on the base, never a successful empty
            # candidate. This subtracts the file's existing startup overhead.
            baseline[path] = prior

    # Re-exported tests and subclasses in another module depend on the source.
    pending = [] if focus else sorted(set(selected) | set(edited) | set(shared))
    visited = set()
    resolved = set()
    while pending:
        source = pending.pop()
        if source in visited:
            continue
        visited.add(source)
        for path in sorted(available):
            if path == source or path not in after:
                continue
            if any(_references(source, path, files.get(path, ""), exports.get(source))
                   for files in (before, after)):
                resolved.add(source)
                if selected.get(path, ()) is None:
                    continue
                names = _consumer_cases(source, path, after[path])
                if names and path in before:
                    selected[path] = sorted(names.union(selected.get(path, ())))
                    old = _python_index(before[path])["tests"]
                    baseline[path] = [n for n in selected[path] if n.removeprefix(module_name(path) + ".") in old]
                else:
                    selected[path] = None
                exports[path] = None
                pending.append(path)
                reasons.append(f"Shared setup fallback: {path} references {source}")
    unknown = sorted(set(shared) - resolved)
    if unknown:
        raise GateError("Cannot isolate affected tests for shared inputs: " + ", ".join(unknown),
                        "selection_error")
    for path, names in selected.items():
        if path in before and (names is None or before[path] == after[path]):
            baseline[path] = names
    return selected, reasons


def _ms(seconds):
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise GateError("Missing or invalid timing")
    return round(seconds * 1000, 3)


def decode(report, paths, *, baseline=False):
    """Validate a fresh runner report. A missing file, outcome or duration is never a pass."""
    if report["jobs"] != 1:
        raise GateError("The measurement runner must use one worker")
    expected = {module_name(p): paths[p] if isinstance(paths, dict) else None for p in paths}
    modules, tests, shared = {}, {}, {}
    for item in report["modules"]:
        name, data = item["name"], item["report"]
        if name not in expected or name in modules or data["module"] != name:
            raise GateError(f"Unexpected or duplicate module: {name}")
        if item["exit_code"] or data.get("ok") is False:
            raise GateError(f"Tests failed in {name}", "failed")
        rows = data["tests"]
        names = expected[name]
        if names is not None and {row[0] for row in rows} != set(names):
            raise GateError(f"Runtime test IDs differ from selection in {name}", "selection_error")
        if (not rows and not (baseline and names == [])) or data.get("tests_run", len(rows)) != len(rows):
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
    if modules.keys() != expected.keys():
        raise GateError("Missing module results: " + ", ".join(sorted(expected.keys() - modules.keys())))
    frontend = {n for n in modules if n.startswith("frontend/")}
    if frontend:
        # Count process start, file imports and shared setup once per Node process.
        events = [e for e in report["timeline"] if e["kind"] == "frontend"]
        if sorted(p for e in events for p in e["files"]) != sorted(frontend):
            raise GateError("Incomplete Node timeline")
        shared["Node startup and fixtures"] = max(0, sum(_ms(e["process_s"]) for e in events)
                                                    - sum(modules[p] for p in frontend))
    return {"tests": tests, "modules": modules, "shared": shared, "wall_ms": _ms(report["wall_s"])}


def full_costs(modules, after, timed):
    """Use complete module totals from the parallel correctness run, never a partial proxy."""
    expected = {module_name(p) for p in after}
    costs, seen, count = {}, set(), 0
    for item in modules:
        name, data = item["name"], item["report"]
        if (name not in expected or name in costs or item["exit_code"] or data["module"] != name
                or not data.get("ok", True) or data.get("leaks") or not data["tests"]):
            raise GateError(f"Invalid full results for {name}")
        total = 0
        for key, seconds, outcome in data["tests"]:
            if outcome not in ("ok", "skip") or (key in timed and outcome != timed[key]["outcome"]):
                raise GateError(f"Unexpected full result for {key}", "failed")
            total += _ms(seconds)
            seen.add(key)
            count += 1
        costs[name] = round(total if data.get("frontend") else _ms(data["import_s"]) + _ms(data["run_s"]), 3)
    if not expected or costs.keys() != expected or timed.keys() - seen:
        raise GateError("Full preflight inventory does not match the candidate")
    return costs, count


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


def cost_warnings(tests, modules):
    warnings = [f"Expensive {name}: {row['score']:g}% of budget" for name, row in tests.items()
                if row["rating"] == "expensive"]
    warnings.extend(f"Selected module work over budget: {name} ({row['median_ms']:g} / {row['limit_ms']:g} ms)"
                    for name, row in modules.items() if row["rating"] == "over")
    return warnings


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
    missing = {t for names in scope.values() if names for t in names} - new.keys()
    if missing:
        raise GateError("No results for " + ", ".join(sorted(missing)), "selection_error")
    removed = sorted(old.keys() - new.keys())
    tests, modules, shared, issues, functional = {}, {}, {}, [], []
    for test, (name, _, outcome) in sorted(new.items()):
        added = test not in old
        affected = (added and not focus) or scope[name] is None or test in scope[name]
        if outcome not in ("ok", "skip"):
            raise GateError(f"Test failed: {test}", "failed")
        if outcome == "skip" and (added or old[test][2] != "skip"):
            functional.append(f"New skip: {test}")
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
    method_ms = round(sum(t["increase_ms"] for t in tests.values()), 3)
    fixture_ms = round(sum(t["increase_ms"] for t in shared.values()), 3)
    added_ms = round(method_ms + fixture_ms, 3)
    total = round(spent + added_ms, 3)
    if total > group_limit:
        issues.append(f"Spec cost {total:g} ms exceeds {group_limit:g} ms")
    group = _series([s["wall_ms"] for s in candidate], [s["wall_ms"] for s in base])
    group.update(test_increase_ms=method_ms, fixture_increase_ms=fixture_ms,
                 added_ms=added_ms, spent_ms=spent, cumulative_ms=total, limit_ms=group_limit)
    return dict(tests=tests, modules=modules, shared=shared, removed=removed, group=group,
                warnings=cost_warnings(tests, modules), functional_issues=functional, issues=functional + issues)
