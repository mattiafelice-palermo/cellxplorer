#!/usr/bin/env python3
"""Exercise the installed merge guard against real Git in disposable repositories.

Run separately from preflight because the scenarios intentionally launch full
Git transactions, interrupted measurements and a hung worker.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from check_test_cost import STATE, environment
from preflight_lock import PATH_ENV, preflight_lock

HERE = Path(__file__).resolve().parent
MODULE = "tests/test_example.py"
SCRIPTS = ("run_backend_tests.py", "test_worker.py", "preflight_lock.py", "node_test_reporter.mjs")


def case(body):
    return ("import unittest, time\nfrom pathlib import Path\n"
            "class Example(unittest.TestCase):\n    def test_example(self):\n        " + body + "\n")


class MergeGuard(unittest.TestCase):
    def invoke(self, *args, success=True):
        proc = subprocess.run(args, cwd=self.repo, env=environment(), capture_output=True,
                              text=True, errors="replace", timeout=100)
        self.assertEqual(proc.returncode == 0, success, proc.stdout + proc.stderr)
        return proc

    def git(self, *args):
        return self.invoke("git", *args).stdout.strip()

    def put(self, path, text):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def branch(self, name, path, text):
        self.git("switch", "-q", "-c", name)
        self.put(path, text)
        tip = self.commit(name)
        self.git("switch", "-q", "main")
        return tip

    def install(self, success=True):
        return self.invoke(sys.executable, HERE / "merge_checked.py", "--install", success=success)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="cx-git-")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "local repo"
        self.repo.mkdir()
        self.state = self.repo / ".git" / STATE
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Merge verifier")
        self.git("config", "commit.gpgSign", "false")
        self.git("config", "core.autocrlf", "false")
        self.put(".gitignore", ".test-cellxplorer/\n__pycache__/\n")
        self.put("tests/__init__.py", "")
        self.put("scripts/__init__.py", "")
        self.put("tests/test_control.py", case("self.assertTrue(True)"))
        # A tiny repository still exercises the actual complete test runner.
        self.put("scripts/preflight.py", """import os, sys
from run_backend_tests import main
assert sys.argv[1:] == ["--full"]
os.environ["CELLXPLORER_PREFLIGHT_RUN_ID"] = "disposable"
flags = [] if os.path.isdir("frontend/tests") else ["--skip-frontend-tests"]
raise SystemExit(main(["--isolation", "process", "--jobs", "2", *flags]))
""")
        for name in SCRIPTS:
            shutil.copyfile(HERE / name, self.repo / "scripts" / name)
        self.base = self.commit("Local runner")

    def report(self):
        return json.loads((self.state / "last.json").read_bytes())

    def blocked(self, branch, status):
        before = self.git("rev-parse", "main")
        result = self.invoke("git", "merge-checked", branch, success=False)
        self.assertEqual(self.git("rev-parse", "main"), before)
        self.assertEqual(self.report()["status"], status, result.stdout + result.stderr)
        return self.report()

    def direct(self, branch, reason, mode="--ff-only"):
        before = self.git("rev-parse", "main")
        error = self.invoke("git", "merge", mode, "--no-edit", branch, success=False).stderr
        self.assertEqual(self.git("rev-parse", "main"), before)
        for part in (reason, "git status", "git merge-checked", "AGENTS.md", "Merge su main"):
            self.assertIn(part, error)
            self.assertLess(error.index(part), error.index("fatal:"), error)

    def test_unchecked_fast_forward_even_after_advisory_pass(self):
        self.install()
        self.branch("good", MODULE, case("self.assertEqual(4, 2 + 2)"))
        result = self.invoke(sys.executable, HERE / "check_test_cost.py", "--candidate", "good",
                             "--test", "tests.test_example", "--json")
        self.assertEqual(json.loads(result.stdout)["status"], "passed")
        self.direct("good", "verifica mancante")

    def test_unchecked_merge_commit(self):
        self.install()
        self.branch("work", "work.txt", "work")
        self.direct("work", "verifica mancante", "--no-ff")

    def test_checked_fast_forward_and_two_parent_merge(self):
        self.install()
        self.install()
        side = self.branch("side", "notes.md", "notes")
        tip = self.branch("codex/777.1-test", MODULE, case("self.assertTrue(True)"))
        self.git("merge-checked", "codex/777.1-test")
        self.assertEqual(self.git("rev-parse", "main"), tip)
        report = self.report()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["spec"], "777")
        self.assertEqual(len(next(iter(report["tests"].values()))["samples_ms"]), 5)
        self.assertFalse(list((self.state / "tickets").iterdir()))
        self.git("merge-checked", "side")
        self.assertEqual(self.report()["status"], "no_test_changes")
        self.assertEqual(self.git("rev-parse", "main"), self.report()["candidate"])
        self.assertEqual(self.git("show", "-s", "--format=%P", "main"), f"{tip} {side}")

    def test_failing_test_and_hook_reason(self):
        self.install()
        self.branch("broken", MODULE, case("self.fail('intentional')"))
        self.blocked("broken", "failed")
        self.direct("broken", "test falliti")

    def test_shared_fixture_failure(self):
        self.put("tests/helper.py", "VALUE = 1\n")
        self.put(MODULE, case("from tests.helper import VALUE\n        self.assertEqual(VALUE, 1)"))
        self.commit("Existing consumer")
        self.install()
        self.branch("fixture", "tests/helper.py", "VALUE = 0\n")
        report = self.blocked("fixture", "failed")
        self.assertIn(MODULE, report["selection"])
        self.assertIn("fallback", report["reasons"][0])

    def test_module_overruns_warn_without_retry_or_override(self):
        self.put("tests/test_time_budget.json", '{"default_module_ms": 1}')
        self.commit("Low module warning threshold")
        self.install()
        tip = self.branch("codex/778-module", MODULE, case("time.sleep(.02)"))
        self.git("merge-checked", "codex/778-module")
        report = self.report()
        self.assertEqual(self.git("rev-parse", "main"), tip)
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["issues"] or report["uncertain"])
        self.assertNotIn("retry_scope", report)
        self.assertNotIn("waived", report)
        self.assertIn("Selected module work over budget", str(report["warnings"]))
        self.assertIn("Full module over budget", str(report["warnings"]))
        self.assertTrue(report["full_preflight"])

    def test_individual_limit(self):
        self.install()
        self.branch("slow", MODULE, case("time.sleep(.15)"))
        report = self.blocked("slow", "blocked")
        self.assertIn("Test over budget", str(report["issues"]))

    def test_signed_exception_for_one_exact_case(self):
        self.install()
        tip = self.branch("codex/777-budget", MODULE, case("time.sleep(.14)"))
        report = self.blocked("codex/777-budget", "blocked")
        key = self.repo.parent / "temporary-owner"
        request = self.repo.parent / "exception.json"
        self.invoke("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
        (self.state / "allowed_signers").write_text("owner " + key.with_suffix(".pub").read_text())
        payload = {k: report[k] for k in ("base", "tip", "tree", "spec")}
        name, row = next(iter(report["tests"].items()))
        payload["exceptions"] = [dict(kind="test", id=name, samples_ms=row["samples_ms"],
                                      limit=300, reason="Exercise signature verification",
                                      attempts="Bounded delay", coverage="Real clock in disposable repo")]
        data = json.dumps(payload)
        request.write_text(data)
        self.invoke("ssh-keygen", "-Y", "sign", "-f", key, "-n", "cellxplorer-test-cost", request)
        request.write_text(data + " ")
        self.invoke("git", "merge-checked", "codex/777-budget", "--approval", request, success=False)
        self.assertIn("signature", str(self.report()["issues"]))
        self.assertEqual(self.git("rev-parse", "main"), self.base)
        # A bad signature was the second rejection. The re-signed request must
        # now also answer the fresh review challenge.
        challenge, = (self.state / "reviews").glob("*/request.json")
        payload.update(decision="retry", challenge=json.loads(challenge.read_bytes())["challenge"])
        request = self.repo.parent / "reviewed-exception.json"
        request.write_text(json.dumps(payload))
        self.invoke("ssh-keygen", "-Y", "sign", "-f", key, "-n", "cellxplorer-test-cost", request)
        self.git("merge-checked", "codex/777-budget", "--approval", request)
        self.assertEqual(self.git("rev-parse", "main"), tip)
        self.assertEqual(self.report()["tests"][name]["limit_ms"], 300)

    def test_candidate_cannot_relax_policy_or_self_approve(self):
        self.install()
        self.branch("looser", "tests/test_cost_policy.json", '{"group_ms": 5000}')
        self.assertIn("Unapproved policy change", str(self.blocked("looser", "blocked")["issues"]))

    def test_modified_case_compared_against_starting_main(self):
        self.put(MODULE, case("self.assertEqual(4, 2 + 2)"))
        self.commit("Existing test")
        self.install()
        self.branch("changed", MODULE, case("time.sleep(.13)"))
        report = self.blocked("changed", "blocked")
        row = next(iter(report["tests"].values()))
        self.assertEqual(row["change"], "affected")
        self.assertEqual(len(row["base_samples_ms"]), 5)
        self.assertGreater(row["increase_ms"], 100)

    def test_empty_runner_results_are_not_a_successful_empty_selection(self):
        self.install()
        self.branch("empty", MODULE, "# Missing tests\n")
        before = self.git("rev-parse", "main")
        self.invoke("git", "merge-checked", "empty", success=False)
        self.assertEqual(self.git("rev-parse", "main"), before)
        self.assertIn(self.report()["status"], {"failed", "error", "selection_error"})

    def test_checkout_with_local_edits_is_preserved(self):
        self.install()
        self.branch("clean", MODULE, case("self.assertTrue(True)"))
        self.put("tests/__init__.py", "# User change")
        self.invoke("git", "merge-checked", "clean", success=False)
        self.assertEqual(self.git("rev-parse", "main"), self.base)
        self.assertEqual((self.repo / "tests/__init__.py").read_text(), "# User change")
        self.assertFalse(self.git("stash", "list"))

    def test_group_across_children(self):
        self.put("tests/test_cost_policy.json", '{"group_ms": 70}')
        self.commit("Small cumulative allowance")
        self.install()
        self.branch("codex/777.1-first", MODULE, case("time.sleep(.04)"))
        self.git("merge-checked", "codex/777.1-first")
        self.branch("codex/777.2-next", "tests/test_second.py", case("time.sleep(.04)"))
        report = self.blocked("codex/777.2-next", "blocked")
        self.assertGreaterEqual(report["group"]["spent_ms"], 39)
        self.assertGreater(report["group"]["cumulative_ms"], 70)
        self.assertIn("Spec cost", str(report["issues"]))

    def test_preflight_has_priority_over_an_active_installed_checker(self):
        self.install()
        attempts = self.repo.parent / "attempts"
        lock = self.repo.parent / "normal-preflight.lock"
        body = (f"attempts = Path({str(attempts)!r})\n"
                "        run = attempts.read_text() if attempts.exists() else ''\n"
                "        attempts.write_text(run + 'x')\n"
                "        if not run: time.sleep(20)")
        tip = self.branch("yield-to-preflight", MODULE, case(body))
        env = {**environment(), PATH_ENV: str(lock)}
        with subprocess.Popen(["git", "merge-checked", "yield-to-preflight"], cwd=self.repo, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            deadline = time.monotonic() + 40
            while not attempts.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.025)
            self.assertTrue(attempts.exists())
            # A waiting announcement would prove the cost check blocked the suite.
            with preflight_lock(self.repo, path=lock, announce=self.fail) as acquired:
                self.assertTrue(acquired)
                time.sleep(1)
                self.assertEqual(attempts.read_text(), "x")
            out, err = proc.communicate(timeout=50)
        self.assertEqual(proc.returncode, 0, out + err)
        self.assertIn("Discarding the interrupted cost sample", err)
        self.assertEqual(attempts.read_text(), "x" * 8)  # interrupted + warm-up + five samples + full
        self.assertEqual(self.git("rev-parse", "main"), tip)

    def test_upgrade_preserves_hook_and_ledger_and_refuses_unrecognized_edits(self):
        self.install()
        self.branch("notes", "notes.md", "notes")
        self.git("merge-checked", "notes")
        hook = self.repo / ".git/hooks/reference-transaction"
        history = next((self.state / "history").glob("*.json"))
        saved = hook.read_bytes(), history.read_bytes(), self.git("config", "alias.merge-checked")
        installed = self.state / "bin/test_cost_policy.py"
        expected = installed.read_bytes()
        installed.write_bytes(expected + b"\n# earlier version\n")
        cmd = (sys.executable, HERE / "merge_checked.py", "--upgrade")
        self.invoke(*cmd, success=False)
        self.assertNotEqual(installed.read_bytes(), expected)
        manifest = self.state / "installed.json"
        data = json.loads(manifest.read_bytes())
        for name in ("test_case_index.cjs", "test_worker.py", "cost_calibration.py"):
            del data[name]
            (self.state / "bin" / name).unlink()
        data[installed.name] = hashlib.sha256(installed.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(data))
        self.install(success=False)
        self.invoke(*cmd)
        self.assertEqual(installed.read_bytes(), expected)
        self.assertEqual(saved, (hook.read_bytes(), history.read_bytes(), self.git("config", "alias.merge-checked")))
        self.install()
        self.branch("after", "next.txt", "after")
        self.direct("after", "verifica mancante")

    def signed_decision(self, decision):
        path, = (self.state / "reviews").glob("*/request.json")
        payload = json.loads(path.read_bytes())
        payload["decision"] = decision
        key = self.repo.parent / "temporary-decision-owner"
        if not key.exists():
            self.invoke("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
            (self.state / "allowed_signers").write_text("owner " + key.with_suffix(".pub").read_text())
        request = self.repo.parent / (payload["challenge"] + ".json")
        request.write_text(json.dumps(payload))
        self.invoke("ssh-keygen", "-Y", "sign", "-f", key, "-n", "cellxplorer-test-cost", request)
        return request

    def test_owner_override_after_two_failures(self):
        self.install()
        tip = self.branch("codex/775-slow", MODULE, case("time.sleep(.14)"))
        for i in (1, 2):
            report = self.blocked("codex/775-slow", "blocked")
            self.assertEqual(report["failed_attempts"], i)
        review = self.invoke("git", "merge-checked", "codex/775-slow", success=False)
        self.assertIn("STOP", review.stderr)
        self.assertIn("ask the user", review.stderr)
        self.assertEqual(self.git("rev-parse", "main"), self.base)
        approval = self.signed_decision("override")
        self.git("merge-checked", "codex/775-slow", "--approval", approval)
        self.assertEqual(self.git("rev-parse", "main"), tip)
        history = json.loads((self.state / "history" / (tip + ".json")).read_bytes())
        self.assertEqual(history["owner_decision"], "override")
        self.assertIn("Test over budget", str(history["waived"]))
        self.assertGreater(history["added_ms"], 100)
        self.assertTrue(self.report()["full_preflight"])

    def test_owner_override_cannot_waive_correctness_or_be_replayed(self):
        self.install()
        self.branch("codex/776-fail", MODULE, case("self.fail('correctness')"))
        self.blocked("codex/776-fail", "failed")
        self.blocked("codex/776-fail", "failed")
        approval = self.signed_decision("override")
        self.invoke("git", "merge-checked", "codex/776-fail", "--approval", approval, success=False)
        self.assertEqual(self.report()["status"], "failed")
        replay = self.invoke("git", "merge-checked", "codex/776-fail", "--approval", approval, success=False)
        self.assertIn("STOP", replay.stderr)
        self.assertEqual(self.git("rev-parse", "main"), self.base)

    def test_hung_worker(self):
        self.put("tests/test_cost_policy.json", '{"timeout_s": 2}')
        self.commit("Short inactivity deadline")
        self.install()
        self.branch("hang", MODULE, case("time.sleep(300)"))
        self.blocked("hang", "timeout")

    def test_concurrent_main_change(self):
        signal = self.repo.parent / "measuring"
        self.install()
        doc = self.branch("docs", "notes.md", "work")
        self.branch("measured", MODULE, case(f"Path({str(signal)!r}).touch()\n        time.sleep(.07)"))
        with subprocess.Popen(["git", "merge-checked", "measured"], cwd=self.repo, env=environment(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            deadline = time.monotonic() + 40
            while not signal.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(signal.exists(), "Worker did not start")
            self.git("merge-checked", "docs")
            out, err = proc.communicate(timeout=90)
        self.assertNotEqual(proc.returncode, 0, out + err)
        self.assertEqual(self.report()["status"], "stale", out + err)
        self.assertEqual(self.git("rev-parse", "main"), doc)
        self.assertFalse((self.repo / MODULE).exists())

    def test_node(self):
        self.install()
        file = "frontend/tests/number.test.ts"
        self.branch("node-test", file, 'import test from "node:test"\ntest("number", () => {})\n')
        self.git("merge-checked", "node-test")
        self.assertEqual(self.report()["selection"], [file])
        self.assertIn("Node startup and fixtures", self.report()["shared"])

    def test_only_changed_python_bodies_repeat(self):
        counts = self.repo.parent / "counts"
        marker = f"with Path({str(counts)!r}).open('a') as f: f.write"
        source = (case(marker + "('X')") + "    def test_control(self):\n        " + marker + "('C')\n")
        self.put(MODULE, source)
        self.commit("Existing methods")
        self.install()
        self.branch("filtered", MODULE, source.replace("('X')", "('Y')") +
                    "    def test_added(self):\n        " + marker + "('A')\n")
        self.git("merge-checked", "filtered")
        self.assertCountEqual(counts.read_text(), "X" * 6 + "Y" * 7 + "A" * 7 + "C")
        self.assertEqual(self.report()["full_preflight"]["tests"], 4)

    def test_unchanged_failure_blocks_even_without_test_edits(self):
        self.put(MODULE, case("self.fail('regression')"))
        self.commit("Unchanged regression check")
        self.install()
        self.branch("no-tests", "app.py", "value = 1")
        report = self.blocked("no-tests", "failed")
        self.assertEqual(report["stage"], "full preflight")

    def test_only_edited_node_cases_repeat_with_literal_titles(self):
        counts = self.repo.parent / "counts"
        file = "frontend/tests/number.test.ts"
        source = ('import test from "node:test"\nimport { appendFileSync } from "node:fs"\n'
                  f'const log = (v: string) => appendFileSync({json.dumps(str(counts))}, v)\n'
                  'test("a (b) + [c]?", () => log("X"))\ntest("a b", () => log("C"))\n')
        self.put(file, source)
        self.commit("Node cases")
        self.install()
        self.branch("filtered-node", file, source.replace('log("X")', 'log("Y")'))
        with patch.dict(os.environ, NODE_PATH=str(HERE.parent / "frontend/node_modules")):
            self.git("merge-checked", "filtered-node")
        self.assertCountEqual(counts.read_text(), "X" * 6 + "Y" * 7 + "C")
        self.assertEqual(self.report()["full_preflight"]["tests"], 3)

    def test_preserve_existing_hooks_and_alias(self):
        self.git("config", "core.hooksPath", ".custom")
        self.install(success=False)
        self.assertEqual(self.git("config", "core.hooksPath"), ".custom")
        self.git("config", "--unset", "core.hooksPath")
        self.git("config", "alias.merge-checked", "status")
        self.install(success=False)
        self.assertEqual(self.git("config", "alias.merge-checked"), "status")
        self.git("config", "--unset", "alias.merge-checked")
        existing = ".git/hooks/reference-transaction"
        self.put(existing, "#!/bin/sh\nexit 0\n")
        self.install(success=False)
        self.assertEqual((self.repo / existing).read_text(), "#!/bin/sh\nexit 0\n")
        self.assertFalse(self.state.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
