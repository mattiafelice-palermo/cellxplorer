"""Spec 134 Part I: documentation-only pushes and release reuse across a documentation-only distance."""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


reuse = load("resolve_preflight_reuse")
docs = load("docs_only_changes")

REPO = "owner/repo"
TAG = "f" * 40


def run(run_id: int, sha: str, *, created: int | None = None) -> dict:
    return {
        "id": run_id,
        "path": ".github/workflows/preflight.yml",
        "name": "CellXplorer preflight",
        "head_sha": sha,
        "event": "push",
        "head_branch": "main",
        "status": "completed",
        "conclusion": "success",
        "created_at": f"2026-12-11T10:{(created if created is not None else run_id):02d}:00Z",
    }


class FakeGitHub:
    """Answers the endpoints the scripts read; ``compares`` maps (base, head) to (status, files)."""

    def __init__(self, runs, jobs=None, compares=None, exact=None):
        self.runs = runs
        self.jobs = jobs or {}
        self.compares = compares or {}
        self.exact = exact or []
        self.calls: list[str] = []

    def __call__(self, endpoint: str):
        self.calls.append(endpoint)
        if "/compare/" in endpoint:
            base, head = endpoint.rsplit("/compare/", 1)[1].split("...")
            status, files = self.compares.get((base, head), ("diverged", []))
            return {"status": status, "files": [{"filename": name} for name in files]}
        if "/jobs?" in endpoint:
            run_id = int(endpoint.split("/runs/")[1].split("/")[0])
            conclusion = self.jobs.get(run_id, "success")
            return {"jobs": [{"name": "Clean Windows preflight", "status": "completed", "conclusion": conclusion}]}
        if "head_sha=" in endpoint:
            return {"workflow_runs": self.exact}
        if "branch=main" in endpoint:
            return {"workflow_runs": self.runs}
        raise AssertionError(endpoint)


class DocsPathTests(unittest.TestCase):
    def test_markdown_and_docs_images_are_documentation(self):
        for path in ("CHANGELOG.md", "AGENTS.md", "docs/specs/134-x.md", "docs/specs/reviews/r.md",
                     "docs/images/plot.png", "frontend/README.md"):
            with self.subTest(path=path):
                self.assertTrue(docs.is_docs_path(path))

    def test_code_data_and_test_read_docs_are_not(self):
        for path in ("backend/app/main.py", "docs/specs/workflow/spec_workflow.py", "docs/mcp-question-set.json",
                     "docs/mcp-question-set.md", "docs/specs/assets/051-biologic-mpr-column-registry.md",
                     "package.json", "tests/fixtures/a.png", ".github/workflows/preflight.yml"):
            with self.subTest(path=path):
                self.assertFalse(docs.is_docs_path(path))

    def test_an_empty_change_is_not_documentation_only(self):
        self.assertFalse(docs.docs_only([]))
        self.assertTrue(docs.docs_only(["README.md", "docs/a.md"]))
        self.assertFalse(docs.docs_only(["README.md", "scripts/preflight.py"]))

    def test_every_markdown_file_a_test_or_script_reads_is_listed(self):
        """A Markdown path named in test or script code (not in a docstring or comment) must be listed."""
        named: set[str] = set()
        for path in [*ROOT.glob("tests/*.py"), *ROOT.glob("scripts/*.py")]:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = {
                id(node.body[0].value)
                for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
            }
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                    named.update(re.findall(r"docs/[\w./-]+\.md", node.value))
                if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                    parts = []
                    current = node
                    while isinstance(current, ast.BinOp) and isinstance(current.op, ast.Div):
                        if isinstance(current.right, ast.Constant) and isinstance(current.right.value, str):
                            parts.insert(0, current.right.value)
                        current = current.left
                    if isinstance(current, ast.Constant) and isinstance(current.value, str):
                        parts.insert(0, current.value)
                    if "docs" in parts:
                        joined = "/".join(parts[parts.index("docs"):])
                        if joined.endswith(".md"):
                            named.add(joined)
        read = {path for path in named if (ROOT / path).is_file()}
        self.assertTrue(read, "the scan found nothing; it is broken")
        self.assertLessEqual(read, set(docs.TEST_READ_DOCS))


class DocsOnlySinceGreenTests(unittest.TestCase):
    def test_documentation_since_the_newest_green_ancestor_is_a_quick_pass(self):
        github = FakeGitHub([run(2, "b" * 40)], compares={("b" * 40, TAG): ("ahead", ["CHANGELOG.md"])})
        self.assertEqual(
            docs.docs_only_since_green(repository=REPO, sha=TAG, api_call=github),
            (True, "only documentation changed since run 2 (1 files)", 2),
        )

    def test_code_since_the_newest_green_ancestor_runs_the_suite(self):
        github = FakeGitHub(
            [run(3, "c" * 40), run(2, "b" * 40)],
            compares={("c" * 40, TAG): ("ahead", ["CHANGELOG.md", "backend/app/main.py"]), ("b" * 40, TAG): ("ahead", ["CHANGELOG.md"])},
        )
        result, reason, run_id = docs.docs_only_since_green(repository=REPO, sha=TAG, api_call=github)
        self.assertEqual((result, run_id), (False, None))
        self.assertIn("code changed since run 3", reason)

    def test_a_newer_failure_on_an_ancestor_is_never_skipped(self):
        github = FakeGitHub(
            [run(3, "c" * 40), run(2, "b" * 40)],
            jobs={3: "failure"},
            compares={("c" * 40, TAG): ("ahead", ["README.md"]), ("b" * 40, TAG): ("ahead", ["README.md"])},
        )
        result, reason, _run = docs.docs_only_since_green(repository=REPO, sha=TAG, api_call=github)
        self.assertFalse(result)
        self.assertIn("failed", reason)

    def test_cancelled_runs_and_other_lines_of_history_are_passed_over(self):
        github = FakeGitHub(
            [run(4, "d" * 40), run(3, "c" * 40), run(2, "b" * 40)],
            jobs={3: "cancelled"},
            compares={("d" * 40, TAG): ("diverged", ["README.md"]), ("b" * 40, TAG): ("ahead", ["docs/a.md"])},
        )
        self.assertEqual(docs.docs_only_since_green(repository=REPO, sha=TAG, api_call=github)[0], True)

    def test_this_run_is_never_its_own_base_and_a_truncated_comparison_runs_the_suite(self):
        github = FakeGitHub(
            [run(9, TAG), run(2, "b" * 40)],
            compares={("b" * 40, TAG): ("ahead", [f"docs/{n}.md" for n in range(300)])},
        )
        result, reason, _run = docs.docs_only_since_green(repository=REPO, sha=TAG, api_call=github, exclude_run=9)
        self.assertFalse(result)
        self.assertIn("too large", reason)

    def test_no_green_run_runs_the_suite(self):
        self.assertFalse(docs.docs_only_since_green(repository=REPO, sha=TAG, api_call=FakeGitHub([]))[0])


class ReleaseReuseTests(unittest.TestCase):
    def test_a_tag_with_no_run_of_its_own_reuses_a_green_ancestor_across_documentation(self):
        github = FakeGitHub([run(2, "b" * 40)], compares={("b" * 40, TAG): ("ahead", ["CHANGELOG.md"])})
        result = reuse.resolve_preflight(repository=REPO, sha=TAG, api_call=github, sleep=lambda _s: None)
        self.assertEqual(result["reuse_preflight"], "true")
        self.assertEqual(result["preflight_run_id"], "2")
        self.assertIn("only documentation changed since run 2", result["preflight_reason"])

    def test_code_between_the_ancestor_and_the_tag_keeps_the_full_fallback(self):
        github = FakeGitHub([run(2, "b" * 40)], compares={("b" * 40, TAG): ("ahead", ["scripts/preflight.py"])})
        result = reuse.resolve_preflight(repository=REPO, sha=TAG, api_call=github, sleep=lambda _s: None)
        self.assertEqual(result["reuse_preflight"], "false")

    def test_the_tags_own_failure_still_blocks_the_release(self):
        exact = run(5, TAG)
        github = FakeGitHub([run(2, "b" * 40)], jobs={5: "failure"}, exact=[exact],
                            compares={("b" * 40, TAG): ("ahead", ["CHANGELOG.md"])})
        with self.assertRaises(reuse.PreflightResolutionError):
            reuse.resolve_preflight(repository=REPO, sha=TAG, api_call=github, sleep=lambda _s: None)

    def test_an_api_error_in_the_documentation_check_keeps_the_full_fallback(self):
        def api(endpoint):
            if "head_sha=" in endpoint:
                return {"workflow_runs": []}
            raise reuse.PreflightResolutionError("offline")

        result = reuse.resolve_preflight(repository=REPO, sha=TAG, api_call=api, sleep=lambda _s: None)
        self.assertEqual(result["reuse_preflight"], "false")
        self.assertIn("documentation-only check failed", result["preflight_reason"])


class PreflightWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT / ".github" / "workflows" / "preflight.yml").read_text(encoding="utf-8")
        cls.job = cls.workflow.split("\n  preflight:\n", 1)[1].split("\n  dependency-installer-equivalence:", 1)[0]

    def test_a_newer_push_to_main_cancels_an_older_run(self):
        self.assertIn("concurrency:\n  group: preflight-${{ github.ref }}", self.workflow)
        self.assertIn(
            "cancel-in-progress: ${{ github.ref == 'refs/heads/main' && github.event_name == 'push' }}",
            self.workflow,
        )
        self.assertIn("actions: read", self.workflow)
        self.assertNotIn("actions: write", self.workflow)

    def test_documentation_only_pushes_skip_every_suite_step(self):
        self.assertIn("python scripts/docs_only_changes.py", self.job)
        self.assertIn("if: github.event_name == 'push'", self.job)
        self.assertIn("Documentation-only quick pass", self.job)
        skip = "if: steps.docs.outputs.docs_only != 'true'"
        steps = ("Set up Node.js", "Install backend dependencies", "Install frontend dependencies",
                 "Build the locked updater signature verifier", "Run CellXplorer preflight")
        for step in steps:
            with self.subTest(step=step):
                block = self.job.split(f"name: {step}", 1)[1][:200]
                self.assertIn(skip, block)
        self.assertEqual(self.job.count(skip), len(steps))


if __name__ == "__main__":
    unittest.main()
