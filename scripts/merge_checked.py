#!/usr/bin/env python3
"""Install the local ref guard or verify and merge a branch from a clean main checkout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from check_test_cost import (MAIN, STATE, GateError, display, environment, evaluate_plan, git,
                             plan, resolve, signed_request, state_dir, write_json)
from preflight_lock import _try_lock, _unlock

TICKET = "CELLXPLORER_MERGE_TICKET"
HOOK = "reference-transaction"
ORIGINAL_FILES = ("merge_checked.py", "check_test_cost.py", "test_cost_policy.py",
                  "run_backend_tests.py", "preflight_lock.py")
CASE_FILES = (*ORIGINAL_FILES, "test_case_index.cjs", "test_worker.py")
FILES = (*CASE_FILES, "cost_calibration.py")
ALIAS = "alias.merge-checked"
HELP = "Run git status before retrying git merge-checked <branch>. See AGENTS.md, section Merge su main."


def launcher():
    exe = shlex.quote(Path(sys.executable).as_posix())
    return ('!f() { d=$(git rev-parse --path-format=absolute --git-common-dir) || exit 1; '
            f'exec {exe} "$d/{STATE}/bin/merge_checked.py" "$@"; }}; f')


def hook_path(root):
    hooks = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    if git(root, "config", "--get", "core.hooksPath", check=False).returncode != 1:
        raise GateError("Existing core.hooksPath. Preserve it and arrange explicit integration first.")
    if hooks.resolve() != (state_dir(root).parent / "hooks").resolve():
        raise GateError("Unexpected hooks directory")
    return hooks / HOOK


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_installation(root, *, upgrading=False):
    state = state_dir(root)
    manifest = json.loads((state / "installed.json").read_bytes())
    hook = hook_path(root)
    if (git(root, "config", "--get", ALIAS, check=False).stdout.strip() != manifest["alias"]
            or not os.access(hook, os.X_OK) or digest(hook) != manifest[HOOK]):
        raise GateError("Local hook or alias changed. Inspect the installation before merging.")
    files = FILES
    if upgrading:
        for old in (ORIGINAL_FILES, CASE_FILES):
            if set(manifest) == {*old, HOOK, "alias"}:
                files = old
    for name in files:
        if digest(state / "bin" / name) != manifest[name]:
            raise GateError(f"Installed checker changed: {name}")
    return manifest


def upgrade_checker(root, src, previous, hashes):
    """Replace only verified checker files. Keep the existing hook, alias and local ledger."""
    state = state_dir(root)
    if any(previous[key] != hashes[key] for key in (HOOK, "alias")):
        raise GateError("Hook or alias differs. Review the installation with the owner.")
    if any((state / "tickets").glob("*")):
        raise GateError("A checked merge is authorizing an update. Retry the upgrade later.")
    with tempfile.TemporaryDirectory(dir=state, prefix="upgrade-") as name:
        staging = Path(name)
        changed = [key for key in FILES if previous.get(key) != hashes[key]]
        for key in changed:
            shutil.copyfile(src / key, staging / key)
            if key in previous:
                shutil.copyfile(state / "bin" / key, staging / (key + ".old"))
            elif os.path.lexists(state / "bin" / key):
                raise GateError(f"Refusing to overwrite an existing file: {key}")
            if digest(staging / key) != hashes[key] or (
                    key in previous and digest(staging / (key + ".old")) != previous[key]):
                raise GateError("Checker changed during upgrade")
        if verify_installation(root, upgrading=True) != previous:
            raise GateError("Installation changed during upgrade")
        replaced = []
        try:
            for key in changed:
                os.replace(staging / key, state / "bin" / key)
                replaced.append(key)
            write_json(state / "installed.json", hashes)
            verify_installation(root)
        except BaseException:
            for key in replaced:
                if key in previous:
                    os.replace(staging / (key + ".old"), state / "bin" / key)
                else:
                    (state / "bin" / key).unlink()
            write_json(state / "installed.json", previous)
            raise
    print("Updated the installed checker. Preserved the hook, alias and merge history.")


def install(root, *, upgrade=False):
    state = state_dir(root)
    hook = hook_path(root)
    src = Path(__file__).resolve().parent
    template = src.parent / ".githooks" / HOOK
    hashes = {n: digest(src / n) for n in FILES}
    hashes.update({HOOK: digest(template), "alias": launcher()})
    if (state / "installed.json").exists():
        previous = verify_installation(root, upgrading=True)
        if previous == hashes:
            print("Local main protection is already installed.")
            return
        if upgrade:
            return upgrade_checker(root, src, previous, hashes)
        raise GateError("A different version is installed. Preserve the existing hook and review the upgrade.")
    if upgrade:
        raise GateError("No previous installation to upgrade")
    if (os.path.lexists(hook) or (state / "bin").exists()
            or git(root, "config", "--get", ALIAS, check=False).returncode != 1):
        raise GateError("Existing reference-transaction hook, checker or alias. Nothing overwritten.")
    hook.parent.mkdir(parents=True, exist_ok=True)
    (state / "bin").mkdir(parents=True)
    for name in FILES:
        shutil.copyfile(src / name, state / "bin" / name)
    git(root, "config", "--local", ALIAS, hashes["alias"])
    write_json(state / "installed.json", hashes)
    with hook.open("xb") as handle:
        handle.write(template.read_bytes())
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    verify_installation(root)
    print(f"Installed {hook}. Use git merge-checked <branch> from main.")


def rejection(state, old, new):
    try:
        last = json.loads((state / "last.json").read_bytes())
    except (OSError, ValueError):
        last = {}
    if last.get("base") == old and last.get("candidate") == new:
        reasons = {"failed": "test falliti (tests failed)", "blocked": "limiti superati (cost check blocked)",
                   "timeout": "timeout", "error": "verification error", "selection_error": "selection error"}
        if last.get("status") in reasons:
            return reasons[last["status"]]
    return "verifica mancante (missing verification for this exact main and candidate)"


def authorize(root, old, new):
    # A report is evidence for an operator, never a reusable merge permit.
    state = state_dir(root)
    key = os.environ.get(TICKET, "")
    if not re.fullmatch(r"[a-f0-9]{64}", key):
        raise GateError(rejection(state, old, new))
    path = state / "tickets" / key
    try:
        entry = json.loads(path.read_bytes())
        path.unlink()
    except (OSError, ValueError) as exc:
        raise GateError("Missing or consumed merge verification") from exc
    if (entry["base"] != old or entry["candidate"] != new or entry["expires"] < time.time()
            or entry["status"] not in ("passed", "no_test_changes") or resolve(root, MAIN) != old):
        raise GateError("Stale verification. Main or the exact candidate changed.")
    # Only records whose candidate is reachable from main count towards later spending.
    write_json(state / "history" / (new + ".json"), entry)


def ready(root):
    if git(root, "symbolic-ref", "-q", "HEAD") != MAIN:
        raise GateError("Run the checked merge from a checkout of local main.")
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise GateError("Tracked changes on main. Preserve them before merging.")
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge"):
        if Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", marker)).exists():
            raise GateError(f"Operation in progress: {marker}")


@contextmanager
def review_lock(state, spec):
    """Keep simultaneous attempts for one parent from losing a failure or reusing consent."""
    directory = state / "reviews" / hashlib.sha256(spec.encode()).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "lock").open("a+b") as handle:
        if not _try_lock(handle):
            raise GateError("A checked merge for this spec is already running.")
        try:
            yield directory
        finally:
            _unlock(handle)


def confirm_on_desktop(branch, result, choice, failures):
    """Interactive owner action only. No command-line switch can answer the prompt."""
    if os.name != "nt":
        raise GateError("Use a signed owner decision on this platform.")
    import ctypes

    action = ("Override all timing and confidence limits for this merge only"
              if choice == "override" else "Allow one more checked attempt without waiving limits")
    message = (f"{action}?\n\nBranch: {branch}\nSpec: {result['spec']}\n"
               f"Main: {result['base']}\nTip: {result['tip']}\nTree: {result['tree']}\n\n"
               f"Last failure: {failures['reason'][:600]}\n\n"
               "All correctness checks must pass. If they do, this updates main immediately.")
    # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND. Default to No.
    if ctypes.windll.user32.MessageBoxW(None, message, "CellXplorer owner review", 0x10134) != 6:
        raise GateError("Owner declined. Keep the merge paused.")


def review_message(directory, branch):
    return ("Two checked merges failed. STOP. Run git status and ask the user for feedback. "
            "Do not retry, change branch names or approve an override yourself. "
            f"The owner can run git merge-checked {branch} --owner-review retry "
            "or --owner-review override for timing only. "
            f"Signed decision template: {directory / 'request.json'}")


def review_request(directory, result, failures):
    request = {key: result[key] for key in ("base", "tip", "tree", "spec")}
    request.update(challenge=failures["challenge"], decision="retry", exceptions=[])
    write_json(directory / "request.json", request)


def previous_failures(state, record, result):
    if record.exists():
        return json.loads(record.read_bytes())
    # An upgraded 134.5 clone can substantiate at most its most recent
    # rejection. Never infer earlier failures from a branch name alone.
    last = state / "last.json"
    if last.exists():
        saved = json.loads(last.read_bytes())
        if (saved.get("status") in ("failed", "error", "blocked", "timeout", "selection_error")
                and "failed_attempts" not in saved and saved.get("mode") == "diff"
                and all(saved.get(k) == result[k] for k in ("base", "tip", "tree", "spec"))):
            return {"count": 1}
    return {"count": 0}


def merge(root, branch, spec=None, approval=None, review=None):
    state = state_dir(root)
    if not (state / "installed.json").exists():
        raise GateError("Install the local hook with python scripts/merge_checked.py --install first.")
    installed = verify_installation(root)
    ready(root)
    if branch.startswith("-") or git(root, "check-ref-format", "refs/heads/" + branch, check=False).returncode:
        raise GateError("Expected a local branch name")
    target = "refs/heads/" + branch
    result = plan(root, MAIN, target, spec)
    if result["candidate"] == result["base"]:
        print("Already up to date.")
        return
    with review_lock(state, result["spec"]) as directory:
        record = directory / "failures.json"
        failures = previous_failures(state, record, result)
        decision = None
        if failures["count"] >= 2:
            review_request(directory, result, failures)
            if review:
                confirm_on_desktop(branch, result, review, failures)
                decision = review
            elif approval:
                doc = signed_request(root, result, approval)
                if doc.get("challenge") == failures["challenge"]:
                    decision = doc.get("decision")
            if decision not in ("retry", "override"):
                raise GateError(review_message(directory, branch))
            # Consume before running anything. A crash or failed attempt cannot
            # turn this one decision into an unlimited retry permission.
            failures["challenge"] = secrets.token_hex(24)
            write_json(record, failures)
            review_request(directory, result, failures)
        elif review:
            raise GateError("Owner review is available only after two failed checked attempts.")
        if resolve(root, MAIN) != result["base"] or resolve(root, target) != result["tip"]:
            raise GateError("Merge changed during review. Inspect git status.")
        evaluate_plan(root, result, approval=approval, guarded=True, owner_decision=decision)
        if (resolve(root, MAIN) != result["base"] or resolve(root, target) != result["tip"]
                or verify_installation(root) != installed):
            result.update(status="stale", issues=["Main, the source branch or the checker changed during tests"])
        if result["status"] in ("passed", "no_test_changes"):
            display(result, state / "last.json")
            try:
                land(root, state, result)
            except GateError as exc:
                if resolve(root, MAIN) != result["base"]:
                    raise
                result.update(status="error", issues=[str(exc)])
        if result["status"] not in ("passed", "no_test_changes"):
            failures = dict(count=failures["count"] + 1, challenge=secrets.token_hex(24),
                            reason=" | ".join(result["issues"])[:1500], tip=result["tip"], base=result["base"])
            write_json(record, failures)
            result["failed_attempts"] = failures["count"]
            if failures["count"] >= 2:
                review_request(directory, result, failures)
                result["issues"].append(review_message(directory, branch))
            display(result, state / "last.json")
            raise GateError(f"Verification {result['status']}. Main was not updated.")
        record.unlink(missing_ok=True)
        (directory / "request.json").unlink(missing_ok=True)


def land(root, state, result):
    ready(root)
    token = secrets.token_hex(32)
    path = state / "tickets" / token
    entry = {key: result[key] for key in ("base", "tip", "candidate", "tree", "spec", "status")}
    entry.update(added_ms=result["group"]["added_ms"], cumulative_ms=result["group"]["cumulative_ms"],
                 owner_decision=result.get("owner_decision"), waived=result.get("waived", []),
                 tests=len(result.get("tests", {})), grants=result["grants"], expires=time.time() + 120)
    write_json(path, entry)
    try:
        # Even a divergent feature is now a fast-forward to the exact two-parent commit tested.
        # The prepared hook validates the actual locked old and new object IDs.
        proc = subprocess.run(["git", "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore",
                               "--no-edit", result["candidate"]], cwd=root,
                              env={**environment(), TICKET: token})
        if proc.returncode or path.exists() or resolve(root, MAIN) != result["candidate"]:
            raise GateError("Git could not complete the checked update.")
    finally:
        path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    setup = parser.add_mutually_exclusive_group()
    setup.add_argument("--install", action="store_true")
    setup.add_argument("--upgrade", action="store_true", help="Update a verified checker from this checkout")
    parser.add_argument("--spec")
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--owner-review", choices=("retry", "override"),
                        help="Owner only. Confirm a single action in a Windows dialog after two failures.")
    parser.add_argument("--reference-transaction", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("branch", nargs="?")
    args = parser.parse_args()
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
        if args.reference_transaction:
            authorize(root, *args.reference_transaction)
        elif args.install or args.upgrade:
            install(root, upgrade=args.upgrade)
        elif args.branch:
            merge(root, args.branch, args.spec, args.approval, args.owner_review)
        else:
            parser.error("Provide a local branch or --install")
    except (GateError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Merge su main: {exc}", file=sys.stderr)
        if not args.reference_transaction:
            print(HELP, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
