"""Deterministic checks for Spec 134.5. Real Git scenarios live in scripts/verify_merge_gate.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_test_cost as checker  # noqa: E402
import merge_checked as guard  # noqa: E402
import test_cost_policy as cost  # noqa: E402
from run_backend_tests import Budget  # noqa: E402

FILE = "tests/test_values.py"
MOD = "tests.test_values"
FIRST = MOD + ".Values.test_first"
SECOND = MOD + ".Values.test_second"
NODE = "frontend/tests/values.test.ts"
SOURCE = """class Values:
    def test_first(self): return 1
    def test_second(self): return 2
"""
DEFAULT = Budget(100, 2000, {}, {})


def runs(times, *, setup=0, status="ok"):
    series = []
    for i in range(6):
        methods = {name: (MOD, t[i] if isinstance(t, list) else t, status) for name, t in times.items()}
        duration = sum(row[1] for row in methods.values()) + setup
        series.append(dict(tests=methods, modules={MOD: duration} if methods else {},
                           shared={MOD: setup} if methods else {}, wall_ms=duration + 1200))
    return series


def compare(old, new, *, names=None, budget=DEFAULT, limit=500, **kwargs):
    return cost.evaluate(old, new, {FILE: names}, budget, limit, **kwargs)


class SelectionTests(unittest.TestCase):
    def test_changed_method_and_new_method(self):
        changed = SOURCE.replace("return 2", "return 3") + "    def test_third(self): pass\n"
        selected, why = cost.select({FILE: SOURCE}, {FILE: changed}, {FILE})
        self.assertEqual(selected, {FILE: [SECOND, MOD + ".Values.test_third"]})
        self.assertFalse(why)

    def test_setup_or_dynamic_cases_expand_to_module_and_dependents(self):
        files = {FILE: SOURCE, "tests/test_more.py": "from tests.test_values import Values",
                 "tests/test_other.py": "import tests.test_more"}
        for update in ("import shared\n" + SOURCE, "def load_tests(): pass\n" + SOURCE, "invalid!"):
            selected, why = cost.select(files, {**files, FILE: update}, {FILE})
            self.assertEqual(selected, dict.fromkeys(files))
            self.assertTrue(why)

    def test_shared_fixture_is_never_an_empty_diff(self):
        files = {FILE: SOURCE, NODE: ""}
        for shared in ("tests/setup.py", "frontend/tests/support/shared.ts", "data/fixtures/data.json",
                       "scripts/test_worker_state.py"):
            selected, why = cost.select(files, files, {shared})
            self.assertEqual(selected, dict.fromkeys(files))
            self.assertIn(shared, why[0])
        with self.assertRaises(cost.GateError) as raised:
            cost.select({}, {}, {"tests/setup.py"})
        self.assertEqual(raised.exception.status, "selection_error")

    def test_node_file_and_focused_module(self):
        files = {FILE: SOURCE, NODE: "test('a', cb)"}
        self.assertEqual(cost.select({}, files, {NODE})[0], {NODE: None})
        self.assertEqual(cost.select({}, files, set(), [MOD])[0], {FILE: None})
        self.assertEqual(cost.select({}, files, {"docs/intro.md"}), ({}, []))
        with self.assertRaises(cost.GateError):
            cost.select({}, files, set(), ["tests.absent"])

    def test_exact_focus_scores_one_case_and_rejects_missing_ids(self):
        selected, why = cost.select({}, {FILE: SOURCE}, set(), [FIRST])
        self.assertEqual(selected, {FILE: [FIRST]})
        samples = runs({FIRST: 9, SECOND: 110})
        result = compare(runs({}), samples, names=[FIRST], focus=True)
        self.assertEqual(list(result["tests"]), [FIRST])
        with self.assertRaises(cost.GateError):
            compare(runs({}), samples, names=["absent"], focus=True)
        broad = compare(runs({}), samples, names=["generated"])
        self.assertEqual(broad["expanded"], [MOD])
        self.assertEqual(list(broad["tests"]), [FIRST, SECOND])


class CostTests(unittest.TestCase):
    def test_equal_evidence_gives_equal_scores_at_every_boundary(self):
        for value, label in ((10, "excellent"), (25, "good"), (50, "acceptable"),
                             (50.001, "expensive"), (100, "expensive"), (100.001, "over")):
            with self.subTest(value=value):
                samples = [600, 0, value, value, 500, value]
                result = compare(runs({}), runs({FIRST: samples}))
                self.assertEqual(result, compare(runs({}), runs({FIRST: samples})))
                row = result["tests"][FIRST]
                self.assertEqual((row["score"], row["rating"]), (value, label))
                self.assertEqual(row["cold_ms"], 600)
                self.assertEqual(row["samples_ms"], samples[1:])
                self.assertTrue(row["variable"])
                self.assertEqual(bool(result["issues"]), value > 100)
                self.assertEqual(bool(result["warnings"]), label == "expensive")

    def test_cumulative_group_charges_increases_including_shared_cost_exactly_once(self):
        before = runs({FIRST: 80, SECOND: 10}, setup=5)
        after = runs({FIRST: 1, SECOND: 40}, setup=10)
        result = compare(before, after, spent=465)
        self.assertFalse(result["issues"])
        group = result["group"]
        self.assertEqual(group["median_ms"], 1251)
        self.assertEqual(group["test_increase_ms"], 30)
        self.assertEqual(group["fixture_increase_ms"], 5)
        self.assertEqual(group["cumulative_ms"], 500)
        self.assertIn("Spec cost", compare(before, after, spent=466)["issues"][0])

    def test_unrelated_method_noise_is_excluded_but_module_limit_applies(self):
        result = compare(runs({FIRST: 10, SECOND: 25}), runs({FIRST: 2100, SECOND: 40}), names=[SECOND])
        self.assertEqual(list(result["tests"]), [SECOND])
        self.assertEqual(result["group"]["added_ms"], 15)
        self.assertIn("Module over budget", result["issues"][0])

    def test_new_case_needs_its_own_exception(self):
        existing = Budget(100, 2000, {MOD + ".Values": 300}, {})
        before, after = runs({FIRST: 150}), runs({FIRST: 150, SECOND: 160})
        result = compare(before, after, budget=existing)
        self.assertEqual(result["issues"], ["Test over budget: " + SECOND])
        accepted = compare(before, after, budget=existing, grants={("test", SECOND): 170})
        self.assertEqual(accepted["issues"], [])
        self.assertEqual(accepted["group"]["added_ms"], 160)

    def test_missing_results_new_skips_and_inconsistent_inventory_block(self):
        self.assertTrue(compare(runs({}), runs({FIRST: 1}, status="skip"))["issues"])
        for bad in (runs({FIRST: 1})[:-1], runs({FIRST: 1}, status="fail"),
                    runs({FIRST: 1})[:-1] + runs({SECOND: 1})[-1:]):
            with self.assertRaises(cost.GateError):
                compare(runs({}), bad, grants={("test", FIRST): 9999})

    def test_policy_requires_approval_to_loosen_effective_limit(self):
        a = Budget(100, 2000, {MOD: 300, FIRST: 90}, {})
        b = Budget(100, 2000, {MOD: 300}, {})
        base, new = (a, cost.DEFAULTS), (b, {**cost.DEFAULTS, "group_ms": 800})
        self.assertEqual(len(cost.policy_changes(base, new, {})), 2)
        grants = {("test", FIRST): 300, ("policy", "group_ms"): 800}
        self.assertEqual(cost.policy_changes(base, new, grants), [])
        for bad in (True, 0, -1, float("inf"), float("nan")):
            with self.assertRaises(cost.GateError):
                cost.positive(bad)

    def test_reject_incomplete_or_duplicate_reports(self):
        data = dict(module=MOD, tests_run=1, tests=[[FIRST, .01, "ok"]], ok=True,
                    import_s=.002, run_s=.013, fixture_s=.003)
        item = dict(name=MOD, report=data, exit_code=0)
        report = dict(jobs=1, modules=[item], wall_s=.1)
        self.assertEqual(cost.decode(report, [FILE])["shared"], {MOD: 5})
        for update in ({"jobs": 2}, {"modules": []}, {"modules": [item, item]},
                       {"modules": [dict(item, exit_code=1)]}):
            with self.assertRaises(cost.GateError):
                cost.decode({**report, **update}, [FILE])
        for rows in ([], [[FIRST, -1, "ok"]], [[FIRST, 1, "error"]], data["tests"] * 2):
            data["tests"] = rows
            with self.assertRaises(cost.GateError):
                cost.decode(report, [FILE])

    def test_node_overhead_is_charged_once_for_a_shard(self):
        data = dict(module=NODE, frontend=True, tests=[[NODE + "::x", .01, "ok"]])
        report = dict(jobs=1, modules=[dict(name=NODE, report=data, exit_code=0)], wall_s=.5,
                      timeline=[dict(kind="frontend", files=[NODE], process_s=.12)])
        self.assertEqual(cost.decode(report, [NODE])["shared"], {"Node startup and fixtures": 110})
        report["timeline"] = []
        with self.assertRaises(cost.GateError):
            cost.decode(report, [NODE])


class VerificationTests(unittest.TestCase):
    def test_single_use_ticket_rejects_mismatched_base_or_candidate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(guard, "state_dir", return_value=Path(tmp)):
            token = "1" * 64
            path = Path(tmp) / "tickets" / token
            for base, new in (("bad", "tip"), ("main", "bad"), ("main", "tip")):
                checker.write_json(path, dict(base="main", candidate="tip", status="passed", expires=1e12))
                with patch.dict(guard.os.environ, {guard.TICKET: token}), patch.object(guard, "resolve", return_value="main"):
                    if (base, new) == ("main", "tip"):
                        guard.authorize(Path(tmp), base, new)
                    else:
                        with self.assertRaises(cost.GateError):
                            guard.authorize(Path(tmp), base, new)
                    self.assertFalse(path.exists())
                    with self.assertRaises(cost.GateError):
                        guard.authorize(Path(tmp), base, new)

    def test_failure_is_never_no_changes(self):
        with patch.object(checker, "measure", side_effect=ValueError("Invalid report")):
            self.assertEqual(checker.evaluate_plan(ROOT, {})["status"], "error")
        with patch.object(checker, "measure", side_effect=cost.GateError("timeout", "timeout")):
            self.assertEqual(checker.evaluate_plan(ROOT, {})["status"], "timeout")
