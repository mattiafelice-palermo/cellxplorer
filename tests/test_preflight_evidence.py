"""The routine gate must account for every check, including the private matrix."""
from __future__ import annotations

import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import preflight

evidence = preflight.preflight_evidence
ROOT = Path(__file__).resolve().parents[1]


class RoutineTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.files = set()
        for rel in [
            "backend/app/config.py", "backend/app/services/calc.py", "scripts/preflight.py",
            "scripts/check_versions.py", "scripts/run_backend_tests.py", "tests/db_template.py",
            "tests/fixtures/golden_analysis/approval.json", "frontend/src/main.tsx", *evidence.MATRIX_UI,
            "frontend/tests/one.test.ts", "frontend/tests/two.test.ts", "docs/topic.md",
        ]:
            self.put(rel, "one")
        self.put("tests/fixtures/golden_analysis/manifest.json", '{"sources":[]}')
        for stem in evidence.ALWAYS | {evidence.MATRIX, "test_multi_source_regression",
                                      "test_docs_only_changes", "test_a", "test_b", "test_c", "test_d"}:
            self.put(f"tests/{stem}.py", "pass")
        self.put("tests/test_b.py", "from tests.test_a import Base")
        self.put("tests/test_c.py", "import test_b")
        self.put("tests/test_d.py", 'path = root / "frontend" / "src"')
        (self.root / "frontend/node_modules").mkdir()
        (self.root / "frontend/dist").mkdir()
        (self.root / "frontend/dist/index.html").write_text("bundle")
        self.enterContext(patch.object(evidence, "_inventory", return_value=self.files))
        self.runtime = self.enterContext(patch.object(evidence, "_runtime", return_value="tools"))
        self.enterContext(patch.object(preflight, "frontend_toolchain_fingerprint", return_value="node"))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.baseline = evidence.snapshot(self.root)
        self.frontend = ["frontend/tests/one.test.ts", "frontend/tests/two.test.ts"]
        self.commands = []

    def put(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        self.files.add(rel)

    def plan(self):
        return evidence.select(self.root, self.baseline, evidence.snapshot(self.root))[0]

    def test_scientific_and_frontend_checks_stay_fresh_even_on_an_exact_hit(self):
        self.assertEqual(self.plan(), sorted("tests." + name for name in evidence.ALWAYS))
        self.assertTrue({
            "tests.test_golden_analysis", "tests.test_golden_approval_checkpoints",
            "tests.test_private_mb_release", "tests.test_continued_import_recordings",
        }.issubset(self.plan()))
        self.assertNotIn("tests.test_time_capacity_reference", self.plan())
        self.put("frontend/src/main.tsx", "two")
        self.assertIn("tests.test_d", self.plan())
        self.assertNotIn("tests.test_time_capacity_reference", self.plan())

    def test_same_size_edits_with_same_timestamp_and_transitive_test_imports(self):
        path = self.root / "tests/test_a.py"
        stat = path.stat()
        path.write_text("True")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        for test in ("test_a", "test_b", "test_c", "test_multi_source_regression", "test_docs_only_changes"):
            self.assertIn("tests." + test, self.plan())

    def test_shared_science_toolchain_and_inventory_changes_force_every_check(self):
        for rel in ["backend/app/services/calc.py", "scripts/run_backend_tests.py", "tests/db_template.py",
                    "tests/fixtures/golden_analysis/approval.json", *evidence.MATRIX_UI]:
            with self.subTest(path=rel):
                self.put(rel, "two")
                self.assertIsNone(self.plan())
                self.put(rel, "one")
        self.runtime.return_value = "changed tools"
        self.assertIsNone(self.plan())
        self.runtime.return_value = "tools"
        self.put("tests/test_new.py", "pass")
        self.assertIsNone(self.plan())

    def test_an_ignored_collection_is_checked_by_content_without_storing_its_names(self):
        for folder in (*evidence.PRIVATE, "tests/fixtures"):
            directory = self.root / folder
            directory.mkdir(parents=True, exist_ok=True)
            file = directory / "fixture.bin"
            file.write_bytes(b"abc")
            self.assertIsNone(self.plan())
            self.baseline = evidence.snapshot(self.root)
            evidence.publish(self.root, self.baseline)
            self.assertNotIn("fixture.bin", (self.root / evidence.STORE).read_text())
            file.write_bytes(b"xyz")
            self.assertIsNone(self.plan())
            file.unlink()
            self.assertIsNone(self.plan())

    def test_external_manifest_paths_disable_reuse(self):
        manifest = self.root / "data/maccor-audit/manifest.json"
        manifest.parent.mkdir(parents=True)
        (manifest.parent.parent / "outside.bin").write_bytes(b"abc")
        manifest.write_text('{"cases":[{"local_path":"../outside.bin"}]}')
        self.assertIsNone(evidence.begin(self.root, full=False))

    def test_corruption_custom_reports_interruption_and_unreadable_inputs(self):
        evidence.publish(self.root, self.baseline)
        path = self.root / evidence.STORE
        path.write_text(path.read_text().replace("shared", "tampered"))
        self.assertIsNone(evidence.read_baseline(self.root))
        evidence.publish(self.root, self.baseline)
        self.assertIsNotNone(evidence.begin(self.root, full=False).modules)
        self.assertIsNone(evidence.begin(self.root, full=False).modules)
        with patch.object(evidence, "_tree", side_effect=PermissionError()):
            self.assertIsNone(evidence.begin(self.root, full=False))
        with patch.dict(os.environ, CELLXPLORER_REFERENCE_REPORT="requested"):
            self.assertIsNone(evidence.begin(self.root, full=False))

    def fake_run(self, command, cwd, env):
        self.commands.append(command)
        if "run_backend_tests.py" not in command[1]:
            return 0
        if "--report" in command:
            index = command.index("--report")
            report = Path(command[index+1])
            names = command[index+2:]
        else:
            report = self.root / ".test-cellxplorer/test-report.json"
            names = ["tests." + stem for stem in self.baseline.tests] + self.frontend
        report.parent.mkdir(exist_ok=True)
        report.write_text(json.dumps({
            "preflight_run": env.get("CELLXPLORER_PREFLIGHT_RUN_ID"),
            "modules": [dict(name=name, exit_code=0, report=dict(
                module=name, tests=[[name, 0.1, "skip" if name == "tests.test_d" else "ok"]]
            )) for name in names],
        }))
        return 0

    def run_gate(self, **kw):
        self.commands.clear()
        return preflight.run_preflight(
            root=self.root, node_executable="node", npm_executable="npm",
            verify_inputs=True, run_command=kw.pop("run_command", self.fake_run), **kw
        )

    def runner(self):
        return next(c for c in self.commands if "run_backend_tests.py" in c[1])

    def test_only_a_complete_run_can_publish_new_evidence(self):
        self.assertEqual(self.run_gate(), 0)
        self.assertNotIn("--report", self.runner())
        original = (self.root / evidence.STORE).read_bytes()
        self.put("tests/test_a.py", "True")
        for _ in range(2):
            self.assertEqual(self.run_gate(), 0)
            command = self.runner()
            self.assertIn("tests.test_a", command)
            self.assertIn("tests.test_d", command)  # previous skip
            self.assertNotIn("tests.test_time_capacity_reference", command)
            for name in self.frontend:
                self.assertIn(name, command)
            self.assertEqual(original, (self.root / evidence.STORE).read_bytes())
        self.assertEqual(self.run_gate(no_cache=True), 0)
        self.assertNotIn("--report", self.runner())
        self.assertNotEqual(original, (self.root / evidence.STORE).read_bytes())

    def test_only_explicit_full_run_can_supply_the_merge_record(self):
        receipt = self.root / "shared/base-tip.json"
        with patch.object(evidence, "merge_receipt", return_value=receipt):
            self.assertEqual(self.run_gate(), 0)
            self.assertFalse(receipt.exists())
            self.assertEqual(self.run_gate(no_cache=True), 0)
            payload = json.loads(receipt.read_bytes())["payload"]
            self.assertEqual(payload["pair"], "base-tip")
            self.assertTrue(payload["run"])
            self.assertEqual(len(payload["modules"]), len(self.baseline.tests) + len(self.frontend))
            self.assertNotEqual(self.run_gate(no_cache=True, run_command=lambda *a, **k: 1), 0)
            self.assertFalse(receipt.exists())

    def test_ci_and_no_cache_always_run_full_and_force_compilation(self):
        evidence.publish(self.root, self.baseline)
        for key in ("CI", "GITHUB_ACTIONS", "CELLXPLORER_PREFLIGHT_NO_CACHE"):
            with self.subTest(key=key), patch.dict(os.environ, {key: "1"}):
                self.assertEqual(self.run_gate(), 0)
                self.assertEqual(len(self.commands), 4)
                self.assertNotIn("--report", self.runner())

    def test_bundle_output_and_ui_edits_require_frontend_checks(self):
        self.assertEqual(self.run_gate(), 0)
        self.assertEqual(self.run_gate(), 0)
        self.assertEqual(len(self.commands), 2)
        (self.root / "frontend/dist/index.html").write_text("different")
        self.assertEqual(self.run_gate(), 0)
        self.assertEqual(len(self.commands), 4)
        self.put("frontend/src/main.tsx", "edited")
        self.assertEqual(self.run_gate(), 0)
        self.assertEqual(len(self.commands), 4)
        self.assertIn("tests.test_d", self.runner())

    def test_explicit_and_implicit_full_cli_modes_cannot_use_quick_selection(self):
        with patch.object(preflight, "preflight_lock", return_value=unittest.mock.MagicMock()) as mock_lock, \
                patch.object(preflight, "run_preflight", return_value=0) as execute, \
                patch.object(preflight, "run_quick_preflight") as quick:
            for mode in ("--full", "--no-cache"):
                self.assertEqual(preflight.main([mode]), 0)
                self.assertTrue(execute.call_args.kwargs["no_cache"])
            with patch.dict(os.environ, GITHUB_ACTIONS="true"):
                self.assertEqual(preflight.main(["--quick"]), 0)
                self.assertTrue(execute.call_args.kwargs["no_cache"])
            quick.assert_not_called()
            self.assertEqual(mock_lock.return_value.__enter__.call_count, 3)

    def test_failed_or_stale_runs_cannot_certify_anything(self):
        self.assertEqual(self.run_gate(), 0)
        self.assertEqual(self.run_gate(run_command=lambda *args: 0), 1)
        self.assertIsNone(evidence.read_baseline(self.root))
        self.assertEqual(self.run_gate(), 0)
        self.assertEqual(self.run_gate(run_command=lambda *args: 1), 1)
        self.assertIsNone(evidence.read_baseline(self.root))

    def test_concurrent_edit_and_duplicate_results_fail_verification(self):
        for kind in ("edit", "duplicate"):
            def run(command, cwd, env):
                code = self.fake_run(command, cwd, env)
                if "run_backend_tests.py" in command[1]:
                    if kind == "edit":
                        self.put("frontend/src/main.tsx", "edited")
                    else:
                        report = self.root / ".test-cellxplorer/test-report.json"
                        data = json.loads(report.read_bytes())
                        data["modules"][-1] = data["modules"][0]
                        report.write_text(json.dumps(data))
                return code
            with self.subTest(kind=kind):
                self.assertEqual(self.run_gate(run_command=run), 1)
                self.assertIsNone(evidence.read_baseline(self.root))


class ReferenceDependencies(unittest.TestCase):
    def test_local_imports_of_the_node_matrix_renderer_are_shared_inputs(self):
        pending = [ROOT / "scripts/time_capacity_reference_shades.ts"]
        seen = set()
        while pending:
            path = pending.pop()
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("import(", text)
            for relative in re.findall(r"""(?:from|import)\s*['"](\.[^'"]+)['"]""", text):
                target = (path.parent / relative).resolve()
                if not target.suffix:
                    target = target.with_suffix(".ts")
                name = target.relative_to(ROOT).as_posix()
                self.assertIn(name, evidence.MATRIX_UI)
                if name not in seen and name != "frontend/src/api.ts":  # type-only
                    pending.append(target)
                seen.add(name)
        self.assertEqual(seen, evidence.MATRIX_UI)
