"""Spec 134.6. Three existing cases, separate serial and parallel references."""
from __future__ import annotations

import json
import math
import shutil
import sys
import tempfile
from pathlib import Path
from statistics import median

from test_cost_policy import GateError, REPETITIONS, _ms, _score, cost_warnings, module_name, positive

# Reference medians in ms. Serial on the 100% plan, parallel from the five
# original fullP runs. Changing these requires a reviewed checker upgrade.
REFERENCES = {
    "numeric": ("tests.test_analysis_engine.DerivativeCurveTests."
                "test_even_smoothing_window_is_equivalent_to_next_odd_window", 4.4125, 8.011),
    "storage": ("tests.test_source_and_replicates.SourceAndReplicateTests."
                "test_invalid_xlsx_replacement_preserves_existing_source_identity", 29.3855, 15.371),
    "node": ("frontend/tests/importNoticeColors.test.ts::"
             "import information notices do not use the online-only blue", 4.0756, 7.164),
}


def collect(root, output):
    """Run in the bounded private process, using only the starting revision."""
    import run_backend_tests as runner

    ids = [row[0] for row in REFERENCES.values()]
    modules = [key.rsplit(".", 2)[0] for key in ids[:2]]
    node = ids[-1].split("::")[0]
    samples = {kind: [] for kind in REFERENCES}
    with tempfile.TemporaryDirectory(prefix="cxt-") as directory:
        dest = Path(directory)
        manifest = dest / "cases.json"
        manifest.write_text(json.dumps({k: [v] for k, v in zip(modules + [node], ids)}))
        fixtures = dest / "fixtures"
        fixtures.mkdir()
        options = runner.RunOptions(sys.executable, shutil.which("node"), root, dest, True, 1, set(),
                                    fixture_root=fixtures, case_file=manifest)
        worker = runner.ModuleWorker(options, 0)
        try:
            for i in range(REPETITIONS + 1):
                for kind, module in zip(("numeric", "storage"), modules):
                    code, text, data = worker.run(module)
                    key = REFERENCES[kind][0]
                    if (code or not data or len(data["tests"]) != 1
                            or data["tests"][0][::2] != [key, "ok"]):
                        raise GateError(f"FAIL reference {key}: {text[-400:]}")
                    if i:
                        samples[kind].append(positive(_ms(data["tests"][0][1])))
                path = dest / "node.jsonl"
                code, text, _ = runner.run_frontend_shard(
                    node_executable=options.node_executable, root=root, files=[root / node],
                    results_path=path, case_file=manifest)
                if code:
                    raise GateError(f"FAIL Node reference: {text[-400:]}")
                row = json.loads(path.read_bytes())
                if row["outcome"] != "ok" or node + "::" + row["name"] != ids[-1]:
                    raise GateError("FAIL missing JavaScript reference")
                if i:
                    samples["node"].append(positive(row["ms"]))
        finally:
            worker.close()
    output.write_text(json.dumps(samples), encoding="utf-8")


def profile(samples, *, parallel=False):
    """One common ruler for the pair. Bound the influence of a single noisy reference."""
    ratios = {}
    for kind, (_, serial, full) in REFERENCES.items():
        values = samples[kind]
        if len(values) != (1 if parallel else REPETITIONS):
            raise GateError("Incomplete calibration: " + kind)
        ratios[kind] = median(positive(x) for x in values) / (full if parallel else serial)
    centre = median(ratios.values())
    # Do not let a single stalled reference excuse an arbitrarily slow test.
    def bounded(value):
        return round(min(3., max(.5, min(centre * 1.25, max(centre * .8, value)))), 6)
    factors = dict(backend=bounded(math.sqrt(ratios["numeric"] * ratios["storage"])),
                   shared=bounded(ratios["storage"]), node=bounded(ratios["node"]))
    return dict(raw_ms=samples, factors=factors, ratios=ratios,
                unstable=not .5 <= centre <= 3 or (not parallel and sum(
                    sorted(values)[-2] > 1.5 * sorted(values)[1] for values in samples.values()) >= 2))


def parallel_profile(modules):
    keys = {row[0]: k for k, row in REFERENCES.items()}
    values = {k: [] for k in REFERENCES}
    for item in modules:
        for key, seconds, status in item["report"]["tests"]:
            if key in keys and status == "ok":
                values[keys[key]].append(_ms(seconds))
    if not any(values.values()):
        return None
    return profile(values, parallel=True)


def scale(calibration, name, shared=False):
    if not calibration:
        return 1.
    kind = ("node" if name.startswith(("frontend/", "Node ")) else
            "shared" if shared else "backend")
    return calibration["factors"][kind]


def interval(values):
    """Central observations. With five samples a single outlier cannot change the bounds."""
    if not values:
        return 0., 0.
    ordered = sorted(values)
    trim = len(values) // 5
    return ordered[trim], ordered[-1 - trim]


def group_range(costs, spent, total):
    """Omit one paired observation at a time, keeping each actual round together.

    Summing every case's worst endpoints would assume unrelated spikes all
    happened together and could turn an unchanged suite into an overrun.
    """
    def omit(values, i):
        return median((values[:i] + values[i+1:]) or [0])

    totals = [total]
    drivers = set()
    for i in range(max((len(row["samples_ms"]) for row in costs.values()), default=0)):
        amount = spent
        for key, row in costs.items():
            charge = max(0, omit(row["samples_ms"], i) - omit(row["base_samples_ms"], i))
            if abs(charge - row["increase_ms"]) >= .001:
                drivers.add(key)
            amount += charge
        totals.append(round(amount, 3))
    return min(totals), max(totals), drivers


def rescore(scores, calibration, *, extra=None, second=None):
    """Retain raw results, pool only observations actually repeated and recompute the ledger."""
    costs, uncertain, issues = {}, set(), []
    for field in ("tests", "modules", "shared"):
        for key, row in scores[field].items():
            other = extra and extra[field].get(key)
            for column in ("samples_ms", "base_samples_ms"):
                raw = row.setdefault("raw_" + column, row[column])
                vals = [x / scale(calibration, key, field == "shared") for x in raw]
                if other:
                    row["retry_" + column] = other[column]
                    vals.extend(x / scale(second, key, field == "shared") for x in other[column])
                row[column] = [round(x, 3) for x in vals]
            row["raw_median_ms"] = median(row["raw_samples_ms"])
            values = row["samples_ms"]
            duration = round(median(values), 3)
            previous = round(median(row["base_samples_ms"] or [0]), 3)
            row.update(median_ms=duration, base_ms=previous, increase_ms=round(max(0, duration - previous), 3),
                       variable=max(values) - min(values) > max(5, duration / 2))
            lo, hi = interval(values)
            row["central_ms"] = [lo, hi]
            if field != "modules":
                costs[key] = row
            if field == "shared" or row.get("outcome") == "skip":
                continue
            _score(row, row["limit_ms"])
            if field == "modules":
                continue  # Report the score, but never retry or block for module duration.
            if lo <= row["limit_ms"] < hi:
                uncertain.add(key)
            elif lo > row["limit_ms"]:
                issues.append("Test over budget: " + key)

    group = scores["group"]
    method, setup = [round(sum(r["increase_ms"] for r in scores[k].values()), 3)
                     for k in ("tests", "shared")]
    total = round(group["spent_ms"] + method + setup, 3)
    low, high, drivers = group_range(costs, group["spent_ms"], total)
    group.update(test_increase_ms=method, fixture_increase_ms=setup, added_ms=round(method + setup, 3),
                 cumulative_ms=total, central_ms=[low, high])
    if low > group["limit_ms"]:
        issues.append(f"Spec cost {total:g} ms exceeds {group['limit_ms']:g} ms")
    elif high > group["limit_ms"]:
        uncertain.update(drivers or costs.keys())
    if (second or {}).get("unstable") or (calibration or {}).get("unstable"):
        uncertain.update(scores["tests"])
        issues.clear()
    scores["timing_issues"] = issues
    scores["uncertain"] = sorted(uncertain)
    scores["warnings"] = cost_warnings(scores["tests"], scores["modules"])


def retry_scope(scopes, tests, uncertain):
    """A shared cost requires its original selected cases, never additional neighbours."""
    result = {}
    for path, names in scopes.items():
        module = module_name(path)
        prefix = module + ("." if path.endswith(".py") else "::")
        subset = sorted(k for k in tests if k.startswith(prefix) and k in uncertain)
        if module in uncertain or (path.endswith(".ts") and "Node startup and fixtures" in uncertain):
            result[path] = names
        elif subset:
            result[path] = subset
    return result


if __name__ == "__main__":
    try:
        collect(Path.cwd(), Path(sys.argv[1]))
    except GateError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
