"""The MCP question set against the tools (Spec 126.15).

``docs/mcp-question-set.json`` lists 20 typical scientist questions; the checker in
``scripts/check_mcp_question_set.py`` makes the calls a good assistant would make over a library built
from the committed golden fixtures and checks each expected fact against the tool output. No AI client
is involved. These tests also pin the file's shape, that the generated document is current, that the
help page's numbers match the backend, and that the checker really fails a wrong expectation.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_PRIOR_DATA = os.environ.get("CELLXPLORER_DATA")
_MODULE_DATA_ROOT = Path(tempfile.mkdtemp(prefix="cellxplorer-question-set-test-")).resolve()
os.environ["CELLXPLORER_DATA"] = str(_MODULE_DATA_ROOT)
for _entry in (ROOT / "scripts", ROOT / "tests", ROOT / "backend", ROOT):
    sys.path.insert(0, str(_entry))

import check_mcp_question_set as qs  # noqa: E402
import golden_analysis_support  # noqa: E402
from app.services import mcp_approvals, mcp_render_queue, mcp_sessions, mcp_tasks, mcp_tools  # noqa: E402
from app.services.filesystem_cleanup import remove_tree  # noqa: E402

REQUIRED_TOPICS = {
    "retention": ("retention",),
    "fade rate": ("fade",),
    "rate capability": ("rate capability",),
    "DCIR": ("dcir",),
    "dQ/dV peaks": ("dq/dv",),
    "comparison between cells or groups": ("comparing",),
    "coulombic efficiency": ("coulombic",),
}
OPS = {"eq", "approx", "diff_approx", "gt", "lt", "abs_lt", "all_gt", "is_null", "any_contains"}


class QuestionFileTests(unittest.TestCase):
    """The question file's shape and the generated document (no library needed)."""

    @classmethod
    def setUpClass(cls):
        cls.spec = qs.load_questions()
        cls.questions = cls.spec["questions"]

    def test_twenty_numbered_questions_with_checked_answers(self):
        self.assertEqual([q["id"] for q in self.questions], list(range(1, 21)))
        self.assertEqual(len({q["question"] for q in self.questions}), 20)
        for q in self.questions:
            with self.subTest(question=q["id"]):
                self.assertIn(q["kind"], qs.KINDS)
                self.assertTrue(q["answer"].strip() and q["topic"].strip())
                self.assertTrue(q["calls"], "a question needs at least one tool call")
                self.assertTrue(q["checks"], "a question needs at least one checked fact")

    def test_at_least_two_questions_whose_honest_answer_is_cannot_tell(self):
        self.assertGreaterEqual(sum(q["kind"] == "cannot_tell" for q in self.questions), 2)
        self.assertGreaterEqual(sum(q["kind"] == "caution" for q in self.questions), 1)

    def test_the_required_topics_are_covered(self):
        text = {topic: " ".join(f"{q['topic']} {q['question']}" for q in self.questions).lower() for topic in REQUIRED_TOPICS}
        for topic, words in REQUIRED_TOPICS.items():
            with self.subTest(topic=topic):
                self.assertTrue(any(word in text[topic] for word in words), f"no question covers {topic}")

    def test_calls_and_checks_refer_to_real_tools_and_calls(self):
        known = {tool["name"] for tool in mcp_tools.list_tools()}
        for q in self.questions:
            with self.subTest(question=q["id"]):
                for call in q["calls"]:
                    self.assertIn(call["tool"], known)
                for check in q["checks"]:
                    self.assertIn(check["op"], OPS)
                    self.assertTrue(check["what"].strip())
                    refs = [check["lhs"]] + ([check["rhs"]] if "rhs" in check else [])
                    for ref in refs:
                        self.assertTrue(0 <= ref["call"] < len(q["calls"]), f"check '{check['what']}' points at call {ref['call']}")
                    if check["op"] not in ("is_null",):
                        self.assertTrue("rhs" in check or "value" in check, check["what"])

    def test_the_document_is_generated_from_the_file(self):
        current, expected = qs.doc_is_current()
        self.assertTrue(current, "docs/mcp-question-set.md is out of date: run scripts\\check_mcp_question_set.py --write-doc")
        text = qs.read_doc()
        for q in self.questions:
            self.assertIn(q["question"], text)
        self.assertEqual(text, expected)
        self.assertNotIn("\r", text)

    def test_the_golden_cell_numbers_equal_the_approved_golden_expected_values(self):
        """The cell-101 metrics the questions state equal the committed, approved golden result."""
        expected = json.loads(
            (ROOT / "tests" / "fixtures" / "golden_analysis" / "expected" / "cycles_baseline.json").read_text(encoding="utf-8")
        )["cell_series"][0]["metrics"]
        pattern = re.compile(r"^samples\[id=101\]\.metrics\.(\w+)$")
        compared = 0
        for q in self.questions:
            for check in q["checks"]:
                match = pattern.match(check["lhs"]["path"])
                if not match or check["op"] != "approx" or match.group(1) not in expected:
                    continue
                tol = {"abs_tol": check.get("abs_tol"), "rel_tol": check.get("rel_tol")}
                self.assertTrue(
                    qs._close(expected[match.group(1)], check["value"], tol["abs_tol"], tol["rel_tol"]),
                    f"Q{q['id']}: {match.group(1)} golden {expected[match.group(1)]} vs {check['value']}",
                )
                compared += 1
        self.assertGreaterEqual(compared, 4)
        # The fade rate is the golden per-cycle loss times 100; the first-cycle loss is not in the golden file.
        fade = next(c for q in self.questions for c in q["checks"] if c["lhs"]["path"].endswith("fade_pct_per_100_cycles") and c["op"] == "approx")
        self.assertAlmostEqual(expected["discharge_loss_pct_per_cycle"] * 100, fade["value"], delta=fade["abs_tol"])
        self.assertIsNone(expected["cycles_to_80_pct"])
        self.assertEqual(expected["n_cycles"], 193)


class ToolWordingTests(unittest.TestCase):
    def test_the_summary_tool_warns_about_the_traps_the_question_set_found(self):
        """Q5, Q12 and Q13: the metrics tool says what its numbers assume (a wording fix, not a calculation change)."""
        text = next(t for t in mcp_tools.list_tools() if t["name"] == "get_cycle_metrics")["description"]
        for phrase in ("negative one means the capacity rose", "rate test", "unfinished final cycle", "get_cycle_values"):
            self.assertIn(phrase, text)


class HelpFactsTests(unittest.TestCase):
    def test_the_numbers_in_the_help_page_are_the_backends(self):
        source = (ROOT / "frontend" / "src" / "features" / "mcp" / "mcpHelpContent.ts").read_text(encoding="utf-8")
        block = re.search(r"export const HELP_FACTS = \{(.*?)\} as const;", source, re.S).group(1)
        facts = {name: int(number) for name, number in re.findall(r"(\w+):\s*(\d+)", block)}
        self.assertEqual(facts["bulkGuardCalls"], mcp_sessions.BULK_LIMIT)
        self.assertEqual(facts["bulkGuardMinutes"] * 60, mcp_sessions.BULK_WINDOW_SECONDS)
        self.assertEqual(facts["sessionIdleHours"] * 3600, mcp_sessions.SESSION_IDLE_SECONDS)
        self.assertEqual(facts["maxTasks"], mcp_tasks.MAX_TASKS)
        self.assertEqual(facts["taskIdleHours"] * 3600, mcp_tasks.IDLE_EXPIRY_SECONDS)
        self.assertEqual(set(facts), {"bulkGuardCalls", "bulkGuardMinutes", "sessionIdleHours", "maxTasks", "taskIdleHours"})


class CheckerEngineTests(unittest.TestCase):
    def test_paths_selectors_and_derivations(self):
        data = {"a": [{"id": 1, "v": 5, "f": {"x": None}}, {"id": 2, "v": 9, "f": {"x": None}}], "c": {"x": [1, 2, 3], "y": [0, 7, 2]}}
        self.assertEqual(qs.resolve_path(data, "a[id=2].v"), 9)
        self.assertEqual(qs.resolve_path(data, "a[-1].id"), 2)
        self.assertEqual(qs.resolve_path(data, "a[id=1,v=5].id"), 1)
        self.assertEqual(qs.derive(data["a"], "argmax_by:v"), 2)
        self.assertTrue(qs.derive(data["a"], "all_null:f.x"))
        self.assertEqual(qs.derive(data["c"], "peak_x"), 2)
        self.assertEqual(qs.derive([{"x": 1, "v": 4}, {"x": 7, "v": 1}], "argmin_pair:x:v"), 7)
        self.assertEqual(qs.derive([{"r": 1, "p": 80}, {"r": 2, "p": 40}], "first_below:r:p:50"), 2)
        with self.assertRaises(KeyError):
            qs.resolve_path(data, "a[id=3].v")

    def test_a_wrong_expectation_fails_and_a_missing_field_fails(self):
        results = [{"structuredContent": {"v": 10.0, "items": [{"k": 1}, {"k": 2}]}}]
        lhs = {"call": 0, "path": "v"}
        good = {"what": "w", "lhs": lhs, "op": "approx", "value": 10.0, "abs_tol": 0.01}
        self.assertTrue(qs.evaluate_check(good, results).ok)
        self.assertFalse(qs.evaluate_check({**good, "value": 10.5}, results).ok)
        self.assertFalse(qs.evaluate_check({**good, "op": "lt", "value": 5}, results).ok)
        self.assertFalse(qs.evaluate_check({**good, "lhs": {"call": 0, "path": "nope"}}, results).ok)
        self.assertTrue(qs.evaluate_check({"what": "w", "lhs": {"call": 0, "path": "items", "derive": "len"}, "op": "eq", "value": 2}, results).ok)
        self.assertFalse(qs.evaluate_check({"what": "w", "lhs": lhs, "op": "is_null"}, results).ok)

    def test_any_contains_looks_inside_a_list_of_notes(self):
        results = [{"structuredContent": {"notes": ["first note", "The last cycle (9) is one of them"]}}]
        check = {"what": "w", "lhs": {"call": 0, "path": "notes"}, "op": "any_contains", "value": "last cycle (9)"}
        self.assertTrue(qs.evaluate_check(check, results).ok)
        self.assertFalse(qs.evaluate_check({**check, "value": "last cycle (8)"}, results).ok)
        self.assertFalse(qs.evaluate_check({**check, "lhs": {"call": 0, "path": "missing"}}, results).ok)


class GoldenQuestionSetTests(unittest.TestCase):
    """Every question against the golden-fixture library, through ``mcp_tools.call_tool``."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.env, cls.groups = qs.build_library(_MODULE_DATA_ROOT)
        except Exception:
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)
            raise
        cls.spec = qs.load_questions()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.env.close()
        finally:
            for reset in (mcp_tasks, mcp_render_queue, mcp_approvals):
                reset.reset_for_tests()
            remove_tree(_MODULE_DATA_ROOT, ignore_errors=True)
            golden_analysis_support.restore_data_root_binding(_PRIOR_DATA)

    def test_the_library_is_the_golden_fixtures_and_two_setup_groups(self):
        info = mcp_tools.call_tool(self.env.db, "get_library_info", {}, qs.CLIENT_NAME)["structuredContent"]
        self.assertEqual((info["cells"], info["replicate_groups"]), (3, len(qs.SETUP_GROUPS)))
        found = mcp_tools.call_tool(self.env.db, "find_samples", {}, qs.CLIENT_NAME)["structuredContent"]["samples"]
        self.assertEqual(
            {s["id"]: s["name"] for s in found if s["kind"] == "cell"},
            {101: "golden-cycles-cell", 102: "golden-dcir-cell", 103: "golden-chargeability-cell"},
        )

    def test_every_question_is_answered_by_the_tool_output(self):
        for question in self.spec["questions"]:
            with self.subTest(question=question["id"], topic=question["topic"]):
                outcome = qs.run_question(self.env.db, question, self.groups)
                self.assertIsNone(outcome.error, outcome.error)
                self.assertEqual(len(outcome.checks), len(question["checks"]))
                failed = [f"{c.what} [{c.detail}]" for c in outcome.checks if not c.ok]
                self.assertEqual(failed, [], f"Q{question['id']} {question['question']}")

    def test_a_mutated_expectation_is_caught(self):
        question = copy.deepcopy(next(q for q in self.spec["questions"] if q["id"] == 4))
        question["checks"][1]["value"] = 60.0  # the peak capacity is 51.2 mAh
        outcome = qs.run_question(self.env.db, question, self.groups)
        self.assertFalse(outcome.ok)
        self.assertFalse(outcome.checks[1].ok)

    def test_a_tool_error_fails_the_question(self):
        question = {"id": 99, "calls": [{"tool": "inspect_sample", "args": {"kind": "cell", "id": 999999}}], "checks": []}
        outcome = qs.run_question(self.env.db, question, self.groups)
        self.assertFalse(outcome.ok)
        self.assertIsNotNone(outcome.error)


if __name__ == "__main__":
    unittest.main()
