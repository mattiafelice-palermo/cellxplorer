"""Spec 134 Part H: one full preflight at a time on a machine."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import preflight_lock  # noqa: E402


class PreflightLockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "lock"
        patcher = mock.patch.dict(os.environ, {preflight_lock.PATH_ENV: str(self.path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(preflight_lock.HELD_ENV, None)

    def test_waiting_run_announces_the_holder_then_starts(self):
        messages: list[str] = []
        holder = preflight_lock.preflight_lock(Path("C:/first"), announce=messages.append)
        holder.__enter__()
        self.assertEqual(self.path.stat().st_size, 0, "lock acquisition must not write a shared byte")
        os.environ.pop(preflight_lock.HELD_ENV)  # the second run is another process
        waits: list[float] = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 2:
                os.environ[preflight_lock.HELD_ENV] = "1"
                holder.__exit__(None, None, None)

        with preflight_lock.preflight_lock(Path("C:/second"), announce=messages.append, sleep=sleep) as second:
            self.assertTrue(second)
            self.assertIn("C:/second", preflight_lock.describe_owner(self.path).replace("\\", "/"))
        self.assertEqual(len(waits), 2)
        self.assertTrue(messages[0].startswith("Another preflight is running in C:"))
        self.assertIn("first", messages[0])
        self.assertIn("waiting", messages[0])
        self.assertIn("starting", messages[1])

    def test_a_child_of_the_holder_does_not_lock_again(self):
        with preflight_lock.preflight_lock(Path("C:/first"), announce=self.fail):
            with preflight_lock.preflight_lock(Path("C:/child"), announce=self.fail) as child:
                self.assertFalse(child)

    def test_the_lock_is_free_after_an_error(self):
        with self.assertRaises(RuntimeError):
            with preflight_lock.preflight_lock(Path("C:/first")):
                raise RuntimeError("stage failed")
        with preflight_lock.preflight_lock(Path("C:/next"), announce=self.fail) as again:
            self.assertTrue(again)

    def test_named_modules_take_no_lock_and_the_whole_suite_does(self):
        import run_backend_tests

        calls: list[bool] = []

        def fake_run(args, root):
            calls.append(os.environ.get(preflight_lock.HELD_ENV) == "1")
            return 0

        with mock.patch.object(run_backend_tests, "_run", fake_run):
            run_backend_tests.main(["tests.test_preflight_lock"])
            run_backend_tests.main([])
        self.assertEqual(calls, [False, True])

    def test_preflight_holds_the_lock_for_its_stages(self):
        import preflight

        seen: list[bool] = []
        with mock.patch.object(preflight, "run_preflight",
                               lambda **_: seen.append(os.environ.get(preflight_lock.HELD_ENV) == "1") or 0):
            self.assertEqual(preflight.main([]), 0)
        self.assertEqual(seen, [True])


if __name__ == "__main__":
    unittest.main()
