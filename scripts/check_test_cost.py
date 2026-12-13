#!/usr/bin/env python3
"""Measure a proposed merge in private local clones. This command never authorizes a ref update."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cost_calibration as calibration
from preflight_lock import _owner_path, _try_lock, _unlock, lock_path, preflight_lock
from test_cost_policy import (GateError, REPETITIONS, decode, evaluate, full_costs, module_name, policy,
                              policy_changes, positive, select)

STATE = "cellxplorer-merge"
MAIN = "refs/heads/main"


def environment():
    # Shell aliases and Git hooks export repository-local settings. A child Git in
    # a disposable clone must not operate on the caller's index or refs.
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("GIT_", "CELLXPLORER_", "PYTHONPATH", "NODE_OPTIONS"))}


def git(root, *args, check=True):
    proc = subprocess.run(["git", *args], cwd=root, env=environment(), capture_output=True,
                          timeout=120, encoding="utf-8", errors="replace")
    if check and proc.returncode:
        raise GateError(proc.stderr.strip() or f"git {args[0]} failed")
    return proc.stdout.rstrip("\n") if check else proc


def state_dir(root):
    return Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")) / STATE


def resolve(root, ref):
    return git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")


def ancestor(root, old, new):
    result = git(root, "merge-base", "--is-ancestor", old, new, check=False)
    if result.returncode not in (0, 1):
        raise GateError("Cannot establish commit ancestry")
    return result.returncode == 0


def plan(root, base_ref, branch, spec=None):
    base, tip = resolve(root, base_ref), resolve(root, branch)
    if ancestor(root, base, tip):
        candidate = tip
    elif ancestor(root, tip, base):
        candidate = base
    else:
        merged = git(root, "merge-tree", "--write-tree", base, tip, check=False)
        if merged.returncode:
            raise GateError("Conflicting or unrelated branches. Resolve on the feature branch first.\n"
                            + (merged.stdout or merged.stderr)[-500:])
        tree = merged.stdout.splitlines()[0]
        candidate = git(root, "commit-tree", tree, "-p", base, "-p", tip, "-m",
                        f"Merge {branch} into main")
    changed = set(git(root, "diff", "--no-renames", "--name-only", "-z", base, candidate).split("\0")) - {""}
    label = branch.removeprefix("refs/heads/")
    if label == "HEAD":
        label = git(root, "branch", "--show-current") or tip
    match = re.search(r"(?:^|/)(?:spec[-_])?(\d{3,})(?:\.\d+)?(?:[-_/]|$)", label)
    families = {m[1] for p in changed if (m := re.match(r"docs/specs/(\d{3,})[.-]", p))}
    inferred = match[1] if match else next(iter(families)) if len(families) == 1 else None
    if spec and not re.fullmatch(r"\d{3,}(?:\.\d+)?", spec):
        raise GateError("Use a numbered spec, e.g. --spec 134.5")
    if spec and inferred and spec.split(".")[0] != inferred:
        raise GateError("Spec number conflicts with branch or spec document")
    family = (spec or inferred or "").split(".")[0] or f"branch:{label}"
    return dict(base=base, tip=tip, candidate=candidate, tree=git(root, "rev-parse", candidate + "^{tree}"),
                spec=family, changed=sorted(changed))


def spent_ms(root, base, spec):
    total = 0.0
    for path in (state_dir(root) / "history").glob("*.json"):
        entry = json.loads(path.read_bytes())
        if entry["spec"] == spec and ancestor(root, entry["candidate"], base):
            total += entry["added_ms"]
    return round(total, 3)


def signed_request(root, plan, path):
    # Only the owner holds the signing key. Neither the allowed signers file
    # nor a successful local check can be supplied by a candidate checkout.
    allowed = state_dir(root) / "allowed_signers"
    payload = Path(path).read_bytes()
    if not allowed.is_file() or not shutil.which("ssh-keygen"):
        raise GateError("Owner verification requires local allowed_signers and ssh-keygen")
    sig = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", "owner",
                          "-n", "cellxplorer-test-cost", "-s", str(path) + ".sig"],
                         input=payload, capture_output=True, timeout=15)
    if sig.returncode:
        raise GateError("Invalid owner signature")
    doc = json.loads(payload)
    if any(doc.get(k) != plan[k] for k in ("base", "tip", "tree", "spec")):
        raise GateError("Owner approval belongs to a different merge")
    return doc


def approvals(root, plan, path):
    if not path:
        return {}
    doc = signed_request(root, plan, path)
    result = {}
    for entry in doc["exceptions"]:
        key = entry["kind"], entry["id"]
        if (key in result or key[0] not in {"test", "module", "group", "policy"} or
                not all(isinstance(entry.get(k), str) and entry[k].strip()
                        for k in ("id", "reason", "attempts", "coverage"))):
            raise GateError("Incomplete or duplicate owner exception")
        if len(entry["samples_ms"]) != REPETITIONS:
            raise GateError("Owner exception requires five measurements")
        for value in entry["samples_ms"]:
            positive(value)
        result[key] = positive(entry["limit"])
    return result


def checkout(root, revision, dest):
    # Local object sharing leaves no registered worktree or branch in the source repo.
    git(root, "clone", "--quiet", "--shared", "--no-checkout", "--no-tags",
        "--no-recurse-submodules", "--", str(root), str(dest))
    git(dest, "checkout", "--quiet", "--detach", revision)
    if resolve(dest, "HEAD") != revision:
        raise GateError("Unexpected revision in temporary checkout")
    return {p: (dest / p).read_text(encoding="utf-8-sig")
            for p in git(dest, "ls-files", "-z", "--", "tests", "frontend/tests").split("\0")
            if module_name(p)}


def preflight_active():
    """Observe the normal runner. Never queue ahead of it or write its owner record."""
    path = lock_path()
    if not _owner_path(path).exists():
        return False
    # A terminated process can leave its owner record behind. Check the OS
    # lock only when a record exists, without taking ownership of the file.
    try:
        with path.open("r+b") as handle:
            if not _try_lock(handle):
                return True
            _unlock(handle)
    except FileNotFoundError:
        pass
    return False


def wait_for_preflight(deadline):
    if preflight_active():
        print("Giving preflight priority. Waiting to measure test costs.", file=sys.stderr, flush=True)
        while preflight_active():
            if time.monotonic() >= deadline:
                raise GateError("Timed out waiting for preflight", "timeout")
            time.sleep(0.5)


class _YieldToPreflight(Exception):
    """Only an unfinished private subprocess may be interrupted."""


def run_bounded(command, root, log, *, timeout_s, group_timeout_s):
    deadline = time.monotonic() + group_timeout_s
    while True:
        wait_for_preflight(deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GateError("Test cost measurement timed out", "timeout")
        try:
            return _run_once(command, root, log, timeout_s, remaining)
        except _YieldToPreflight:
            # Never score an interrupted sample or retry a reported failure.
            if any(line.startswith(("FAIL", "ERROR", "AssertionError"))
                   for line in log.read_text(encoding="utf-8", errors="replace").splitlines()):
                raise GateError("Test failure before preflight started", "failed")
            print("Preflight started. Discarding the interrupted cost sample.", file=sys.stderr, flush=True)


def _run_once(command, root, log, timeout_s, group_timeout_s, *, preflight=False):
    """Enforce inactivity and absolute deadlines. Kill descendants including Node/worker children."""
    env = environment()
    env.update(CELLXPLORER_DATA=str(root / ".test-cellxplorer"), PYTHONUNBUFFERED="1", PYTHONHASHSEED="0",
               CARGO_NET_OFFLINE="true", npm_config_offline="true")
    win = os.name == "nt"
    t0 = last = time.monotonic()
    size = 0
    with log.open("wb") as stream:
        process = subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT, start_new_session=not win)
        try:
            while process.poll() is None:
                now = time.monotonic()
                current = log.stat().st_size
                if current != size:
                    size, last = current, now
                if now - last >= timeout_s or now - t0 >= group_timeout_s:
                    raise GateError(f"No progress for {timeout_s:g}s or group exceeded {group_timeout_s:g}s",
                                    "timeout")
                if not preflight and preflight_active() and process.poll() is None:
                    raise _YieldToPreflight
                try:
                    process.wait(timeout=min(0.1, timeout_s, group_timeout_s))
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if process.poll() is None:
                try:
                    if win:
                        subprocess.run(["taskkill.exe", "/T", "/F", "/PID", str(process.pid)],
                                       capture_output=True, timeout=10)
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=10)
    if process.returncode:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        failures = [line for line in lines if line.startswith(("FAIL", "ERROR", "AssertionError"))]
        raise GateError("\n".join((failures or lines[-6:])[:8])[:1000] or "Runner failed",
                        "failed" if failures else "error")


def dependencies(root, limits):
    if (root / "frontend/package-lock.json").is_file():
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            raise GateError("npm is required for the local frontend dependencies")
        run_bounded([npm, "--prefix", "frontend", "ci", "--offline", "--no-audit", "--no-fund"],
                    root, root.parent / "install.log", **limits)


def sample(root, files, index, limits, *, baseline=False):
    if not files:
        return dict(tests={}, modules={}, shared={}, wall_ms=0)
    report = root.parent / f"{root.name}-{index}.json"
    manifest = report.with_suffix(".cases.json")
    write_json(manifest, {module_name(p): names for p, names in files.items()})
    command = [sys.executable, "-u", str(Path(__file__).resolve()), "--run-sample", str(manifest), "--jobs", "1",
               "--report", str(report), "--data-root", str(root.parent / ("cxt-" + root.name))]
    if not (root / "backend/app").is_dir():
        command.extend(["--isolation", "process"])
    try:
        run_bounded([*command, *files], root, report.with_suffix(".log"), **limits)
    except GateError as exc:
        # A Node reporter, Python traceback and worker crash have different
        # console formats. Prefer the actual runner evidence when available.
        if exc.status != "timeout" and report.is_file():
            saved = json.loads(report.read_bytes())
            failed = [row[0] for m in saved["modules"] for row in m.get("report", {}).get("tests", [])
                      if row[2] not in ("ok", "skip")]
            if failed:
                raise GateError("Failed: " + ", ".join(failed) + "\n" + str(exc), "failed") from exc
        raise
    if not report.is_file():
        raise GateError("Runner exited without producing a report")
    return decode(json.loads(report.read_bytes()), files, baseline=baseline)


def verify_full(root, right, result, after, budget, grants, limits, *, prepared):
    """Require a full run for this exact pair, separately from the serial benchmark."""
    result["stage"] = "full preflight"
    pair = result["base"] + "-" + result["candidate"]
    receipt = state_dir(root) / "full" / (pair + ".json")
    if receipt.is_file():
        envelope = json.loads(receipt.read_bytes())
        data = envelope["payload"]
        checksum = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if data["pair"] != pair or not data["run"] or checksum != envelope["sha256"]:
            raise GateError("Invalid full preflight receipt")
        source = "branch"
    else:
        print("Running one full preflight on the exact merge candidate.", file=sys.stderr, flush=True)
        if not prepared:
            dependencies(right, limits)
        log = right.parent / "full.log"
        report = right / ".test-cellxplorer/test-report.json"
        report.unlink(missing_ok=True)
        _run_once([sys.executable, "-u", "scripts/preflight.py", "--full"], right, log,
                  preflight=True, **limits)
        data = json.loads(report.read_bytes())
        if not data.get("preflight_run") or git(right, "status", "--porcelain", "--untracked-files=no"):
            raise GateError("Missing full preflight ID or candidate inputs changed")
        source = "temporary candidate"
    full, count = full_costs(data["modules"], after, result.get("tests", {}))
    profile = calibration.parallel_profile(data["modules"])
    if profile is None and (right / "backend/app").is_dir():
        raise GateError("No reference cases found in full preflight")
    result["full_preflight"] = dict(source=source, tests=count, modules=len(full), calibration=profile)
    for path in result["selection"]:
        name = module_name(path)
        limit = grants.get(("module", name), budget.for_module(name))
        row = result["modules"][name]
        normalized = round(full[name] / calibration.scale(profile, name), 3)
        row.update(full_ms=normalized, full_raw_ms=full[name], full_limit_ms=limit)
        if normalized > limit or (profile and profile["unstable"]):
            message = (f"Full module over budget: {name} ({normalized:g} / {limit:g} ms)"
                       if not profile or not profile["unstable"] else "Full run calibration inconclusive")
            bucket = "waived" if result.get("owner_decision") == "override" else "issues"
            if message not in result.setdefault(bucket, []):
                result[bucket].append(message)
            if bucket == "issues":
                result["status"] = "inconclusive" if profile and profile["unstable"] else "blocked"
    result.pop("stage", None)


def calibrate(left, limits, label):
    if not (left / "backend/app").is_dir():
        return None  # The tiny standalone Git verification repositories have no application.
    output = left.parent / (label + ".calibration.json")
    run_bounded([sys.executable, "-u", str(Path(calibration.__file__).resolve()), str(output)],
                left, output.with_suffix(".log"), **limits)
    return calibration.profile(json.loads(output.read_bytes()))


def measure(root, result, *, focus=(), approval=None, guarded=False, owner_decision=None):
    if owner_decision:
        result["owner_decision"] = owner_decision
    grants = approvals(root, result, approval)
    with tempfile.TemporaryDirectory(prefix="cxg-") as directory:
        left, right = (Path(directory) / n for n in ("base", "candidate"))
        before = checkout(root, result["base"], left)
        after = checkout(root, result["candidate"], right)
        changed = set(result["changed"])
        trusted = policy(left)
        limits = {k: v for k, v in trusted[1].items() if k.endswith("timeout_s")}
        parse_node = any(p.endswith(".test.ts") for p in changed & before.keys() & after.keys())
        if parse_node:
            dependencies(right, limits)
        base_files, removed = {}, []
        selected, reasons = select(before, after, changed, focus, baseline=base_files, removed=removed, root=right)
        result.update(base_scope=base_files, removed=removed)
        result.update(selection=sorted(selected), reasons=reasons, mode="focus" if focus else "diff",
                      scope=selected, warmups=1, repetitions=REPETITIONS, workers=1)
        issues = policy_changes(trusted, policy(right), grants)
        budget, settings = trusted
        limit = grants.get(("group", result["spec"]), settings["group_ms"])
        spent = spent_ms(root, result["base"], result["spec"])
        result.update(policy=settings, grants=[dict(kind=k[0], id=k[1], limit=v) for k, v in grants.items()])
        if not selected:
            result.update(status="blocked" if issues else "no_test_changes", issues=issues,
                          group=dict(added_ms=0, spent_ms=spent, cumulative_ms=spent, limit_ms=limit))
            if guarded and not issues:
                verify_full(root, right, result, after, budget, grants, limits, prepared=parse_node)
            return

        def batch(scopes, previous, label):
            result["stage"] = label + " calibration"
            profile = calibrate(left, limits, label)
            result[label + "_calibration"] = profile
            runs = {left: [], right: []}
            for i in range(REPETITIONS + 1):
                for folder, files in ((right, scopes), (left, previous)):
                    result["stage"] = f"{label} {folder.name} run {i} (0 is warm-up)"
                    runs[folder].append(sample(folder, files, f"{label}-{i}", limits, baseline=folder == left))
            measured = evaluate(runs[left], runs[right], scopes, budget, limit, spent, grants, focus=bool(focus))
            issues.extend(measured["functional_issues"])
            return measured, profile

        started = time.monotonic()

        def wait(seconds):
            if time.monotonic() - started > settings["group_timeout_s"]:
                raise GateError("Timed out waiting for another test cost check", "timeout")
            time.sleep(seconds)

        # Serialize only cost measurements. A full preflight or a bare suite
        # can start immediately, including while a measurement is in progress.
        cost_lock = lock_path().with_name("cellxplorer-test-cost.lock")
        with preflight_lock(root, path=cost_lock, sleep=wait,
                            announce=lambda msg: print(msg.replace("preflight", "cost check"), file=sys.stderr)):
            for folder, files in ((right, selected), (left, base_files)):
                if files and not (folder == right and parse_node):
                    result["stage"] = f"{folder.name} dependencies"
                    dependencies(folder, limits)
            scores, ruler = batch(selected, base_files, "initial")
            calibration.rescore(scores, ruler)
            if scores["uncertain"] and not (issues or scores["timing_issues"] or owner_decision == "override"):
                unreliable = ruler and ruler["unstable"]
                retry = selected if unreliable else calibration.retry_scope(selected, scores["tests"], scores["uncertain"])
                if not retry:
                    raise GateError("No matching cases for uncertain measurements", "selection_error")
                prior = {p: (base_files[p] if names is None else
                             [n for n in names if base_files[p] is None or n in base_files[p]])
                         for p, names in retry.items() if p in base_files}
                result.update(retry_scope=retry, initial_uncertain=scores["uncertain"])
                extra, second = batch(retry, prior, "retry")
                expected = {key for key, row in scores["tests"].items() for p, ids in retry.items()
                            if key.startswith(module_name(p) + ("." if p.endswith(".py") else "::"))
                            and (ids is None or key in ids)}
                if expected != extra["tests"].keys():
                    raise GateError("Test inventory changed during retry")
                for key, row in extra["tests"].items():
                    if key not in scores["tests"] or row["outcome"] != scores["tests"][key]["outcome"]:
                        raise GateError("Test inventory or outcome changed during retry")
                # Only compare complete, identical scopes for setup and module times.
                for path, names in selected.items():
                    if path not in retry or names != retry[path]:
                        extra["modules"].pop(module_name(path), None)
                        extra["shared"].pop(module_name(path), None)
                        if path.endswith(".ts"):
                            extra["shared"].pop("Node startup and fixtures", None)
                result["retry_wall_ms"] = extra["group"]["samples_ms"]
                if unreliable:
                    # Preserve all outcomes. Never pool times measured against
                    # an unusable ruler with a stable set of observations.
                    result["discarded_calibration_series"] = scores
                    scores = extra
                    calibration.rescore(scores, second)
                else:
                    calibration.rescore(scores, ruler, extra=extra, second=second)
        for folder in (left, right):
            if git(folder, "status", "--porcelain", "--untracked-files=no"):
                raise GateError("Tracked inputs changed during measurement")
        result.pop("stage", None)
        scores["removed"] = sorted(set(scores["removed"] + removed))
        timing = list(scores["timing_issues"])
        if scores["uncertain"]:
            timing.append("Inconclusive timing: " + ", ".join(scores["uncertain"]))
        if owner_decision == "override":
            result["waived"] = timing
            timing = []
        scores["issues"] = issues + timing
        status = ("blocked" if issues or (timing and scores["timing_issues"]) else
                  "inconclusive" if timing else "passed")
        result.update(scores, status=status)
        if guarded and status == "passed":
            verify_full(root, right, result, after, budget, grants, limits, prepared=True)


def evaluate_plan(root, result, **kwargs):
    started = time.monotonic()
    try:
        measure(root, result, **kwargs)
    except (GateError, OSError, KeyError, TypeError, ValueError, AttributeError,
            subprocess.SubprocessError) as exc:
        result.update(status=getattr(exc, "status", "error"), issues=[str(exc)])
    result["elapsed_s"] = round(time.monotonic() - started, 3)
    return result


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        json.dump(data, temp, indent=2, allow_nan=False, sort_keys=True)
        temp.write("\n")
    os.replace(temp.name, path)


def display(result, output=None):
    if output == "-":
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return
    if output:
        write_json(Path(output), result)
    print(f"Test cost check  {result['status'].upper()}  {result.get('spec', '')}")
    if ruler := result.get("initial_calibration"):
        print("Reference ms. Local/reference ratios " + ", ".join(
            f"{k} {v:.2f}x" for k, v in ruler["factors"].items()))
    for issue in result.get("waived", ()):
        print("  Owner timing override: " + issue)
    if full := result.get("full_preflight"):
        print(f"Full preflight passed ({full['source']}, {full['tests']} tests in {full['modules']} modules).")
    for reason in result.get("reasons", ()):
        print("  " + reason)
    for name, row in result.get("tests", {}).items():
        print(f"{row['median_ms']:9.3f} ms / {row['limit_ms']:g} ms  {row['score']:7.2f}"
              f"  {row['rating']:10} {name} [{row['change']}, {row['outcome']}]"
              + (" [variable]" if row["variable"] else ""))
    for name in result.get("removed", ()):
        print(f"  Removed: {name}")
    group = result.get("group")
    if group:
        print(f"Group median {group.get('median_ms', 0):.3f} ms. Added {group['added_ms']:.3f} ms. "
              f"Spec total {group['cumulative_ms']:.3f} / {group['limit_ms']:g} ms")
    for warning in result.get("warnings", ()):
        print("  Warning: " + warning)
    for issue in result.get("issues", ()):
        print("  " + issue, file=sys.stderr)
    if output:
        print(f"Report: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="main")
    parser.add_argument("--candidate", default="HEAD")
    parser.add_argument("--spec")
    parser.add_argument("--test", action="append", default=[], metavar="MODULE_OR_ID")
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--json", metavar="PATH", nargs="?", const="-", dest="output")
    args = parser.parse_args()
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
        if args.candidate == "HEAD" and git(root, "status", "--porcelain", "--untracked-files=normal"):
            print("Advisory check uses committed HEAD. Uncommitted files are excluded.", file=sys.stderr)
        result = plan(root, args.base, args.candidate, args.spec)
        evaluate_plan(root, result, focus=args.test, approval=args.approval)
    except (GateError, OSError, subprocess.SubprocessError) as exc:
        result = {"status": "error", "issues": [str(exc)]}
    display(result, args.output)
    return 0 if result["status"] in ("passed", "no_test_changes") else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--run-sample"]:
        from run_backend_tests import main as run_tests
        raise SystemExit(run_tests(sys.argv[3:], root=Path.cwd(), case_file=Path(sys.argv[2])))
    raise SystemExit(main())
