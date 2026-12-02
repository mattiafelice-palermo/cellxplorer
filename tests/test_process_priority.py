import ctypes
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from backend.app.services import process_priority


def _increment(value: int) -> int:
    return value + 1


class ProcessPriorityTests(unittest.TestCase):
    def test_background_helpers_do_not_raise(self):
        self.assertIsInstance(process_priority.apply_background_thread_priority(), bool)
        self.assertIsInstance(process_priority.apply_background_process_priority(), bool)

    def test_background_thread_context_manager(self):
        with process_priority.background_thread_priority(True):
            pass

    def test_process_pool_executor_can_be_created(self):
        with process_priority.process_pool_executor(1) as executor:
            self.assertEqual(list(executor.map(_increment, [1])), [2])

    def test_thread_pool_executor_can_be_created(self):
        with process_priority.thread_pool_executor(1) as executor:
            self.assertEqual(list(executor.map(_increment, [1])), [2])

    @unittest.skipUnless(os.name == "nt", "Windows-only scheduling check")
    def test_apply_background_process_priority_on_windows(self):
        # May return False in restricted test environments; must never raise.
        self.assertIsInstance(process_priority.apply_background_process_priority(), bool)
        self.assertIsInstance(process_priority.apply_background_thread_priority(), bool)

    def test_the_main_process_never_installs_a_watchdog(self):
        self.assertFalse(process_priority.install_parent_death_watchdog())

    @unittest.skipUnless(os.name == "nt", "Windows-only orphan prevention check")
    def test_every_background_pool_worker_watches_its_parent(self):
        from backend.app.services import time_capacity_workers

        for name, make in (("shared executor", lambda: process_priority.process_pool_executor(1)),
                           ("Time/Capacity pool", lambda: time_capacity_workers._new_pool(1))):
            with self.subTest(name), make() as pool:
                self.assertTrue(pool.submit(_watchdog_running).result(timeout=60))

    def test_every_dedicated_background_process_starts_the_watchdog(self):
        """Indexed search runs its own processes, not pools; each entry point must install it too."""
        import inspect
        from backend.app.services import import_search_headers, import_search_watch, import_search_worker

        for entry in (import_search_headers.header_reader, import_search_worker.scan_root,
                      import_search_worker.scan_changes, import_search_watch.watch_root):
            with self.subTest(entry.__name__):
                self.assertIn("install_parent_death_watchdog()", inspect.getsource(entry))

    @unittest.skipUnless(os.name == "nt", "Windows-only orphan prevention check")
    def test_worker_exits_when_parent_is_killed_on_windows(self):
        for name, pool in (("shared executor", "process_priority.process_pool_executor(1)"),
                           ("Time/Capacity pool", "time_capacity_workers._new_pool(1)")):
            with self.subTest(name):
                self._assert_worker_exits_with_killed_parent(pool)

    def _assert_worker_exits_with_killed_parent(self, pool_expression: str):
        repo_root = str(Path(__file__).resolve().parent.parent)
        script = (
            "import os, time; "
            "from backend.app.services import process_priority, time_capacity_workers; "
            f"ex = {pool_expression}; "
            "print(ex.submit(os.getpid).result(), flush=True); "
            "time.sleep(30)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=repo_root,
        )
        worker_pid = None
        try:
            assert proc.stdout is not None
            line = proc.stdout.readline().strip()
            if not line:
                stderr_text = proc.stderr.read() if proc.stderr is not None else ""
                self.fail(f"Parent subprocess failed to emit worker PID: {stderr_text}")
            worker_pid = int(line)

            proc.kill()
            proc.wait(timeout=5)

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            open_process = kernel32.OpenProcess
            open_process.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
            open_process.restype = ctypes.c_void_p
            wait_for_single_object = kernel32.WaitForSingleObject
            wait_for_single_object.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            wait_for_single_object.restype = ctypes.c_ulong
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = (ctypes.c_void_p,)
            close_handle.restype = ctypes.c_int

            deadline = time.monotonic() + 5.0
            exited = False
            while time.monotonic() < deadline:
                handle = open_process(0x00100000, False, worker_pid)
                if not handle:
                    exited = True
                    break
                try:
                    if wait_for_single_object(handle, 0) == 0:
                        exited = True
                        break
                finally:
                    close_handle(handle)
                time.sleep(0.05)

            self.assertTrue(
                exited,
                f"Worker PID {worker_pid} remained alive after parent process was killed",
            )
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if worker_pid is not None:
                subprocess.run(
                    ["taskkill", "/PID", str(worker_pid), "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )


def _watchdog_running() -> bool:
    import threading

    return any(thread.name == "parent-death-watchdog" and thread.is_alive() for thread in threading.enumerate())


if __name__ == "__main__":
    unittest.main()
