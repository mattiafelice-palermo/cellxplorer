"""Data folder path-length check (Spec 128 follow-up) and the test runner's short data root."""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

# These checks compare the real import-time roots in config, cache, analysis_cache
# and cache_maintenance. A reused worker can retain a previous fixture's nested
# cache path (observed as a 194 instead of 185 character tail). Verify the same
# fresh imports the desktop gets, without patching any of the paths under test.
ISOLATED_PROCESS = True

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.services import cache, cache_maintenance, data_path_length, parsing  # noqa: E402


def _runner():
    spec = importlib.util.spec_from_file_location("run_backend_tests", ROOT / "scripts" / "run_backend_tests.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses resolve their module while loading
    spec.loader.exec_module(module)
    return module


def _root_of_length(chars: int) -> str:
    base = "C:\\"
    return base + "d" * (chars - len(base))


class DataPathLengthTests(unittest.TestCase):
    def test_the_tail_is_the_longest_real_cache_path(self):
        tail = data_path_length.cache_path_tail_units()
        root = len(os.path.abspath(str(cache.CACHE_DIR.parent)))
        identity = "x" * parsing._MAX_PARSER_IDENTITY_LENGTH
        longest = cache.time_capacity_derived_index_path("f" * 64, identity)
        self.assertGreaterEqual(tail, len(os.path.abspath(str(longest))) - root)
        self.assertEqual(tail, max(len(os.path.abspath(str(path))) - root for path in data_path_length._representative_cache_paths()))

    def test_the_temporary_name_spellings_still_exist(self):
        import inspect

        from app.services import analysis_cache

        self.assertIn(".candidate-{uuid.uuid4().hex}", inspect.getsource(cache._publish_optimized_raw))
        self.assertIn(".tmp-{uuid.uuid4().hex}", inspect.getsource(analysis_cache))
        self.assertEqual(len(data_path_length.RAW_CANDIDATE_SUFFIX), len(".candidate-") + 32)
        self.assertEqual(len(data_path_length.ANALYSIS_TEMPORARY_SUFFIX), len(".tmp-") + 32)

    def test_a_default_data_folder_fits_and_a_deep_one_does_not(self):
        self.assertEqual(data_path_length.check(r"C:\Users\someone\.cellxplorer")["status"], "ok")
        result = data_path_length.check(_root_of_length(140))
        self.assertEqual(result["status"], "too_long")
        self.assertEqual(result["data_path_chars"], 140)
        self.assertEqual(result["longest_cache_path_chars"], 140 + data_path_length.cache_path_tail_units())
        self.assertEqual(result["limit_chars"], 259)

    def test_the_limit_is_exact(self):
        allowed = data_path_length.check(r"C:\x")["max_data_path_chars"]
        self.assertEqual(data_path_length.check(_root_of_length(allowed))["status"], "ok")
        self.assertEqual(data_path_length.check(_root_of_length(allowed + 1))["status"], "too_long")
        self.assertEqual(data_path_length.check(_root_of_length(allowed))["longest_cache_path_chars"], 259)

    def test_startup_warns_only_for_a_deep_folder(self):
        with self.assertLogs(data_path_length.logger, "WARNING") as logs:
            data_path_length.warn_if_too_long(_root_of_length(140))
        self.assertIn("Windows limit of 259", logs.output[0])
        with self.assertNoLogs(data_path_length.logger, "WARNING"):
            data_path_length.warn_if_too_long(r"C:\Users\someone\.cellxplorer")

    def test_cache_inventory_reports_the_check(self):
        self.assertEqual(
            cache_maintenance._data_path_length(),
            data_path_length.check(cache.CACHE_DIR.parent),
        )


class RunnerDataRootTests(unittest.TestCase):
    def test_runner_tail_matches_the_backend(self):
        self.assertEqual(_runner().CACHE_PATH_TAIL_CHARS, data_path_length.cache_path_tail_units())

    def test_shallow_checkout_keeps_its_test_folder_and_a_deep_one_uses_temp(self):
        runner = _runner()
        modules = ["tests.test_mcp_sources_review3"]
        shallow = Path("C:\\") / "repo"
        self.assertEqual(runner.default_data_root(shallow, modules), shallow / ".test-cellxplorer")
        deep = Path(_root_of_length(120))
        chosen = runner.default_data_root(deep, modules)
        self.assertEqual(chosen.parent, Path(tempfile.gettempdir()))
        self.assertTrue(chosen.name.startswith("cxt-"))
        self.assertEqual(runner.default_data_root(deep, modules), chosen)
        module_dir = chosen / runner.module_data_name(modules[0], short=True)
        self.assertEqual(module_dir, chosen / runner.module_data_name(modules[0], short=True))
        self.assertNotEqual(module_dir.name, runner.module_data_name("tests.test_mcp_sources_review4", short=True))
        # test_mcp_sources_e2e and its importers nest mkdtemp(prefix="e") (9 characters) once more.
        longest = len(os.path.abspath(module_dir)) + 1 + 9 + runner.CACHE_PATH_TAIL_CHARS
        self.assertLessEqual(longest, runner.WINDOWS_MAX_PATH_CHARS)
        self.assertEqual(runner.module_data_name(modules[0], short=False), "tests-test_mcp_sources_review3")


if __name__ == "__main__":
    unittest.main()
