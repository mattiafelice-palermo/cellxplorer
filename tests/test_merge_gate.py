"""Deterministic checks for Spec 134.5. Real Git scenarios live in scripts/verify_merge_gate.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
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

    def test_shared_class_setup_and_dynamic_selection(self):
        files = {FILE: SOURCE, "tests/test_more.py": "from tests.test_values import Values",
                 "tests/test_other.py": "import tests.test_more"}
        update = SOURCE.replace("class Values:", "class Values:\n    def setUp(self): pass")
        selected, why = cost.select(files, {**files, FILE: update}, {FILE})
        self.assertEqual(selected[FILE], [FIRST, SECOND])
        self.assertEqual(set(selected), set(files))
        self.assertTrue(why)
        for update in ("def load_tests(): pass\n" + SOURCE, "invalid!"):
            with self.assertRaises(cost.GateError):
                cost.select(files, {**files, FILE: update}, {FILE})

    def test_new_and_edited_cases_use_distinct_baselines(self):
        base = {}
        changed = SOURCE.replace("return 2", "return 3") + "    def test_third(self): pass\n"
        selected, _ = cost.select({FILE: SOURCE}, {FILE: changed}, {FILE}, baseline=base)
        self.assertEqual(base, {FILE: [SECOND]})
        self.assertEqual(selected[FILE], [SECOND, MOD + ".Values.test_third"])
        source = SOURCE.replace("return 2", "return self._value()") + "    def _value(self): return 2\n"
        selected, _ = cost.select({FILE: source}, {FILE: source.replace("return 2", "return 4")}, {FILE})
        self.assertEqual(selected, {FILE: [SECOND]})

    def test_method_change_does_not_spread_via_shared_helpers_or_similar_names(self):
        helper = "def shared(): return 42\n"
        files = {FILE: helper + SOURCE,
                 "tests/test_helper_user.py": "from tests.test_values import shared as value",
                 "tests/test_other.py": "def test_values_are_correct(): pass",
                 "tests/test_inherited.py": "from tests.test_values import Values as Base",
                 "tests/test_module.py": "from tests import test_values as mod",
                 "tests/test_dynamic.py": "load('tests.test_values')",
                 "tests/test_star.py": "from tests.test_values import *",
                 "tests/test_transitive.py": "import tests.test_inherited"}
        after = {**files, FILE: files[FILE].replace("return 2", "return 3")}
        selected, why = cost.select(files, after, {FILE})
        self.assertEqual(selected[FILE], [SECOND])
        self.assertEqual(files.keys() - selected.keys(), {"tests/test_helper_user.py", "tests/test_other.py"})
        self.assertEqual(len(why), 5)
        after[FILE] = after[FILE].replace("42", "41")
        selected, _ = cost.select(files, after, {FILE})
        self.assertIn("tests/test_helper_user.py", selected)

    def test_node_production_import_is_distinct_from_test_import(self):
        files = {NODE: "test('a', cb)",
                 "frontend/tests/app.test.ts": "import values from '../src/values.ts'",
                 "frontend/tests/other.test.ts": "import './values.test.ts'"}
        selected, _ = cost.select(files, files, {NODE})
        self.assertEqual(set(selected), {NODE, "frontend/tests/other.test.ts"})

    def test_shared_fixture_is_never_an_empty_diff(self):
        user = "from tests.helper import value\n" + SOURCE.replace("return 2", "return value()")
        base = {}
        selected, why = cost.select({FILE: user}, {FILE: user}, {"tests/helper.py"}, baseline=base)
        self.assertEqual(selected, {FILE: [SECOND]})
        self.assertEqual(base, selected)
        self.assertIn("tests/helper.py", why[0])
        files = {FILE: SOURCE, NODE: ""}
        for shared in ("tests/setup.py", "frontend/tests/support/shared.ts", "data/fixtures/data.json",
                       "scripts/test_worker_state.py"):
            with self.assertRaises(cost.GateError) as error:
                cost.select(files, files, {shared})
            self.assertEqual(error.exception.status, "selection_error")
            self.assertIn(shared, str(error.exception))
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
        with self.assertRaises(cost.GateError):
            compare(runs({}), samples, names=["generated"])


class CostTests(unittest.TestCase):
    def test_only_explicit_full_run_can_supply_the_merge_record(self):
        from scripts import preflight_evidence as evidence

        inputs = evidence.Inputs("shared", "ui", {"test_values": "hash"})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "shared/base-tip.json"
            self.enterContext(patch.object(evidence, "merge_receipt", return_value=path))
            self.enterContext(patch.object(evidence, "snapshot", return_value=inputs))
            self.enterContext(patch.dict(checker.os.environ, {}, clear=True))
            report = root / evidence.STORE.with_name("test-report.json")
            for full in (False, True):
                check = evidence.begin(root, full=full)
                data = dict(module=MOD, tests=[[FIRST, .01, "ok"]])
                checker.write_json(report, dict(preflight_run=check.run_id,
                                               modules=[dict(name=MOD, exit_code=0, report=data)]))
                check.finish(root, [])
                self.assertEqual(path.exists(), full)
            payload = json.loads(path.read_bytes())["payload"]
            self.assertEqual((payload["pair"], payload["run"]), ("base-tip", check.run_id))
            self.assertEqual(len(payload["modules"]), 1)
            # A new attempt invalidates the proof even if it fails before reporting.
            failed = evidence.begin(root, full=True)
            with self.assertRaises(ValueError):
                failed.finish(root, [])
            self.assertFalse(path.exists())

    def test_import_only_requires_a_deliberate_empty_base_scope(self):
        data = dict(module=MOD, tests=[], import_s=.02, fixture_s=0, run_s=0)
        report = dict(jobs=1, modules=[dict(name=MOD, report=data, exit_code=0)], wall_s=.03)
        measured = cost.decode(report, {FILE: []}, baseline=True)
        self.assertEqual(measured["shared"][MOD], 20)
        for scopes in ({FILE: []}, {FILE: [FIRST]}, {FILE: None}):
            with self.assertRaises(cost.GateError):
                cost.decode(report, scopes)
        data["tests"] = [[FIRST, .01, "ok"], [SECOND, .02, "ok"]]
        with self.assertRaises(cost.GateError):
            cost.decode(report, {FILE: [FIRST]})

    def test_full_report_covers_timed_and_untimed_cases_and_checks_module_total(self):
        data = dict(module=MOD, tests=[[FIRST, .01, "ok"], [SECOND, 2.1, "ok"]], import_s=.01, run_s=2.11)
        modules = [dict(name=MOD, report=data, exit_code=0)]
        measured = {FIRST: {"outcome": "ok"}}
        self.assertEqual(cost.full_costs(modules, [FILE], measured), ({MOD: 2120}, 2))
        with self.assertRaises(cost.GateError):
            cost.full_costs(modules, [FILE, NODE], measured)
        with self.assertRaises(cost.GateError):
            cost.full_costs(modules, [FILE], {"missing": {"outcome": "ok"}})
        data["tests"][1][2] = "fail"
        with self.assertRaises(cost.GateError):
            cost.full_costs(modules, [FILE], measured)

    def test_matching_full_receipt_avoids_a_second_run_and_checks_entire_module(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp, patch.object(checker, "state_dir", return_value=Path(tmp)):
            data = dict(module=MOD, tests=[[FIRST, .01, "ok"], [SECOND, 2.1, "ok"]], import_s=.01, run_s=2.11)
            payload = dict(pair="base-tip", run="unique", modules=[dict(name=MOD, report=data, exit_code=0)])
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            path = Path(tmp) / "full/base-tip.json"
            checker.write_json(path, dict(payload=payload, sha256=digest))
            result = dict(base="base", candidate="tip", status="passed", selection=[FILE], issues=[], modules={MOD: {}})
            with patch.object(checker, "_run_once") as run:
                checker.verify_full(ROOT, Path(tmp), result, [FILE], DEFAULT, {}, {}, prepared=True)
                run.assert_not_called()
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["issues"], [])
            self.assertIn("Full module over budget", result["warnings"][0])
            self.assertEqual(result["modules"][MOD]["full_ms"], 2120)
            self.assertNotIn("waived", result)
            checker.write_json(path, dict(payload=payload, sha256="stale"))
            with self.assertRaises(cost.GateError):
                checker.verify_full(ROOT, Path(tmp), result, [FILE], DEFAULT, {}, {}, prepared=True)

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

    def test_unrelated_method_noise_is_excluded_and_module_time_only_warns(self):
        result = compare(runs({FIRST: 10, SECOND: 25}), runs({FIRST: 2100, SECOND: 40}), names=[SECOND])
        self.assertEqual(list(result["tests"]), [SECOND])
        self.assertEqual(result["group"]["added_ms"], 15)
        self.assertFalse(result["issues"])
        self.assertIn("Selected module work over budget", result["warnings"][0])
        checker.calibration.rescore(result, None)
        self.assertFalse(result["timing_issues"] or result["uncertain"])
        self.assertIn(MOD, result["warnings"][0])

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


class CalibrationTests(unittest.TestCase):
    def test_crossing_module_threshold_never_triggers_a_retry(self):
        samples = [50, 25, 30, 55, 60, 65]
        result = compare(runs({}), runs({FIRST: samples}), budget=Budget(100, 50, {}, {}))
        checker.calibration.rescore(result, self.profile())
        self.assertEqual(result["modules"][MOD]["central_ms"], [30, 60])
        self.assertIn(MOD, result["warnings"][0])
        self.assertFalse(result["timing_issues"] or result["uncertain"])

    def test_selective_repeat_cannot_loop_or_repeat_the_stable_neighbour(self):
        source = SOURCE.replace("return 1", "return 3").replace("return 2", "return 4")
        observed = []
        def sample(folder, scope, label, limits, *, baseline):
            observed.append((folder.name, scope[FILE]))
            times = {key: 10 for key in scope[FILE]}
            if not baseline:
                times[FIRST] = [70, 70, 90, 99, 101, 105][int(label[-1])]
            return runs(times)[0]
        with (patch.object(checker, "checkout", side_effect=[{FILE: SOURCE}, {FILE: source}]),
              patch.object(checker, "policy", return_value=(DEFAULT, cost.DEFAULTS)),
              patch.object(checker, "spent_ms", return_value=0),
              patch.object(checker, "sample", side_effect=sample),
              patch.object(checker, "preflight_lock", side_effect=lambda *a, **k: nullcontext()),
              patch.object(checker, "git", return_value="")):
            result = checker.evaluate_plan(ROOT, dict(base="old", candidate="tip", changed=[FILE], spec="555"))
        self.assertEqual(result["status"], "inconclusive", result.get("issues"))
        self.assertEqual(len(observed), 24)
        self.assertTrue(all(ids == [FIRST, SECOND] for _, ids in observed[:12]))
        self.assertTrue(all(ids == [FIRST] for _, ids in observed[12:]))

    def test_an_upgrade_counts_only_a_matching_old_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            record = state / "failures.json"
            plan = dict(base="base", tip="tip", tree="tree", spec="775")
            checker.write_json(state / "last.json", dict(**plan, status="blocked", mode="diff"))
            self.assertEqual(guard.previous_failures(state, record, plan)["count"], 1)
            plan["tip"] = "other"
            self.assertFalse(guard.previous_failures(state, record, plan)["count"])
            checker.write_json(record, {"count": 2})
            self.assertEqual(guard.previous_failures(state, record, plan)["count"], 2)

    def profile(self, factor=1):
        return checker.calibration.profile({k: [row[1] * factor] * 5
                                            for k, row in checker.calibration.REFERENCES.items()})

    def test_equal_work_has_equal_cost_under_throttling(self):
        for rate in (1, 2.5):
            scores = compare(runs({FIRST: 12 * rate}, setup=4 * rate),
                             runs({FIRST: 50 * rate, SECOND: 45 * rate}, setup=8 * rate), spent=413)
            checker.calibration.rescore(scores, self.profile(rate))
            self.assertEqual(scores["group"]["cumulative_ms"], 500)
            self.assertEqual(scores["tests"][FIRST]["median_ms"], 50)
            self.assertEqual(scores["tests"][FIRST]["raw_median_ms"], 50 * rate)
            self.assertFalse(scores["timing_issues"] or scores["uncertain"])

    def test_threshold_straddling_repeats_only_the_uncertain_case_once(self):
        profile = self.profile()
        scores = compare(runs({}), runs({FIRST: [20, 84, 89, 99, 110, 125], SECOND: 10}))
        checker.calibration.rescore(scores, profile)
        retry = checker.calibration.retry_scope({FILE: None}, scores["tests"], scores["uncertain"])
        self.assertEqual(retry, {FILE: [FIRST]})
        extra = compare(runs({}), runs({FIRST: 75}))
        extra["modules"].clear()
        extra["shared"].clear()
        checker.calibration.rescore(scores, profile, extra=extra, second=profile)
        self.assertFalse(scores["uncertain"])
        self.assertEqual(len(scores["tests"][FIRST]["samples_ms"]), 10)
        self.assertEqual(len(scores["tests"][SECOND]["samples_ms"]), 5)

    def test_persistent_uncertainty_is_not_a_pass_or_a_proven_overrun(self):
        profile = self.profile()
        runs1 = runs({FIRST: [10, 70, 90, 99, 101, 105]})
        scores = compare(runs({}), runs1)
        checker.calibration.rescore(scores, profile)
        checker.calibration.rescore(scores, profile, extra=compare(runs({}), runs1), second=profile)
        self.assertEqual(scores["uncertain"], [FIRST])
        self.assertFalse(scores["timing_issues"])
        slow = compare(runs({}), runs({FIRST: 111}))
        checker.calibration.rescore(slow, profile)
        self.assertIn("Test over budget", str(slow["timing_issues"]))

    def test_group_repeats_only_variable_charges_and_keeps_spend(self):
        scores = compare(runs({}), runs({FIRST: [80, 60, 70, 80, 95, 98], SECOND: 10}), spent=410)
        checker.calibration.rescore(scores, self.profile())
        self.assertEqual(scores["uncertain"], [FIRST])
        self.assertEqual(scores["group"]["cumulative_ms"], 500)
        self.assertGreater(scores["group"]["central_ms"][1], 500)

    def test_parallel_references_and_bounded_outlier(self):
        c = checker.calibration
        rows = [[key, ms / 1000, "ok"] for key, _, ms in c.REFERENCES.values()]
        profile = c.parallel_profile([dict(report=dict(tests=rows))])
        self.assertEqual(profile["factors"], {"node": 1, "shared": 1, "backend": 1})
        rows[2][1] *= 100
        profile = c.parallel_profile([dict(report=dict(tests=rows))])
        self.assertEqual(profile["factors"]["node"], 1.25)
        with self.assertRaises(cost.GateError):
            c.parallel_profile([dict(report=dict(tests=rows[:-1]))])

    def test_bad_calibration_cannot_turn_a_failure_into_success(self):
        scores = compare(runs({}), runs({FIRST: 10}, status="skip"))
        checker.calibration.rescore(scores, self.profile(8))
        self.assertTrue(scores["uncertain"])
        self.assertIn("New skip", scores["functional_issues"][0])
        with self.assertRaises(cost.GateError):
            self.profile(0)


class VerificationTests(unittest.TestCase):
    def test_stale_owner_record_does_not_block_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preflight.lock"
            path.touch()
            path.with_name(path.name + ".owner.json").write_text("{}")
            with patch.object(checker, "lock_path", return_value=path):
                self.assertFalse(checker.preflight_active())
                with patch.object(checker, "_try_lock", return_value=False):
                    with self.assertRaises(cost.GateError) as error:
                        checker.wait_for_preflight(0)
                    self.assertEqual(error.exception.status, "timeout")

    def test_interrupted_failure_is_never_retried(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(checker, "preflight_active", return_value=False):
            log = Path(tmp) / "failed.log"
            log.write_text("FAIL tests.test_values\n")
            with patch.object(checker, "_run_once", side_effect=checker._YieldToPreflight) as run:
                with self.assertRaises(cost.GateError) as error:
                    checker.run_bounded([], ROOT, log, timeout_s=10, group_timeout_s=100)
                self.assertEqual(error.exception.status, "failed")
                run.assert_called_once()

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
