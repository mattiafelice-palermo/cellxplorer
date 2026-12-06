"""Spec 127.1: several headers in flight per reader process, with per-file blame."""
from __future__ import annotations

import multiprocessing
import os
import queue
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import import_search_headers as headers
from backend.app.services.import_search_headers import read_headers
from backend.app.services.import_search_transport import BatchSpool


def pool_reader(incoming, outgoing, metadata_enabled, threads=1):
    """Thread-pool reader: `crash` kills the whole process, `stall` blocks one thread."""
    requests, results = BatchSpool(incoming), BatchSpool(outgoing)
    lock, busy, work = threading.Lock(), [0], queue.Queue()

    def publish(message):
        with lock:
            results.put(message)

    def read():
        while True:
            fact = work.get()
            publish(dict(kind="started", canonical=fact["canonical"]))
            if fact["canonical"] == "crash":
                os._exit(9)
            if fact["canonical"] == "stall":
                while True:
                    time.sleep(1)
            with lock:
                busy[0] += 1
                peak = busy[0]
            time.sleep(0.15)
            with lock:
                busy[0] -= 1
            publish(dict(kind="result", fact=dict(fact, metadata_state="ready", metadata={},
                                                  reader_pid=os.getpid(), threads=threads, concurrent=peak)))

    for _ in range(threads):
        threading.Thread(target=read, daemon=True).start()
    while True:
        try:
            work.put(requests.get(timeout=0.1)["fact"])
        except queue.Empty:
            continue


def outcomes(names, **options):
    facts = (dict(canonical=name, metadata_state="pending", metadata={"old": "stale"}) for name in names)
    return list(read_headers(facts, readers=options.pop("readers", 2), metadata_enabled=True,
                             timeout=options.pop("timeout", 10), cancelled=options.pop("cancelled", lambda: False),
                             reader=pool_reader, threads=options.pop("threads", 4), **options))


class HeaderPoolTests(unittest.TestCase):
    def setUp(self):
        self.before = {p.pid for p in multiprocessing.active_children()}
        self.dispatches = []
        original = headers.trace

        def trace(event, **values):
            if event == "header_dispatch":
                self.dispatches.append((values["canonical"], values["reader_pid"], values.get("isolated")))
            return original(event, **values)

        patcher = patch.object(headers, "trace", trace)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        deadline = time.monotonic() + 5
        while {p.pid for p in multiprocessing.active_children()} - self.before and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse({p.pid for p in multiprocessing.active_children()} - self.before)

    def test_files_are_read_concurrently_within_the_process_cap(self):
        names = [f"f{n:02d}" for n in range(32)]
        results = outcomes(names, readers=2, threads=4)
        self.assertEqual(sorted(r["canonical"] for r in results), names)
        self.assertTrue(all(r["metadata_state"] == "ready" for r in results))
        self.assertLessEqual(len({r["reader_pid"] for r in results}), 2)
        self.assertGreater(max(r["concurrent"] for r in results), 1)
        self.assertEqual({r["threads"] for r in results}, {4})

    def test_crash_with_siblings_in_flight_blames_only_the_crashing_file(self):
        names = ["crash", *(f"f{n}" for n in range(9))]
        results = outcomes(names, readers=1, threads=4)
        states = {r["canonical"]: r["metadata_state"] for r in results}
        self.assertEqual(sorted(states), sorted(names))
        self.assertEqual([name for name, state in states.items() if state == "unavailable"], ["crash"])
        isolated = {name for name, _, alone in self.dispatches if alone}
        self.assertIn("crash", isolated)  # The culprit was identified alone.
        crashed = next(r for r in results if r["canonical"] == "crash")
        self.assertEqual((crashed["metadata"], crashed["metadata_version"]), ({}, 0))

    def test_hung_file_times_out_then_is_isolated_without_blaming_siblings(self):
        began = time.monotonic()
        names = ["stall", *(f"f{n}" for n in range(7))]
        results = outcomes(names, readers=1, threads=4, timeout=2)
        states = {r["canonical"]: r["metadata_state"] for r in results}
        self.assertEqual(sorted(states), sorted(names))
        self.assertEqual([name for name, state in states.items() if state == "unavailable"], ["stall"])
        self.assertIn("stall", {name for name, _, alone in self.dispatches if alone})
        # One multi-flight deadline, then one fresh single-flight deadline at most.
        self.assertLess(time.monotonic() - began, 2 * 2 + 6)

    def test_admission_holds_new_dispatch_and_idle_grace_closes_readers(self):
        blocked = threading.Event()
        released_at = []
        dispatched_while_blocked = []

        def admitted():
            if blocked.is_set() and released_at and time.monotonic() >= released_at[0]:
                blocked.clear()
            return not blocked.is_set()

        facts = (dict(canonical=f"f{n:02d}", metadata_state="pending", metadata={}) for n in range(16))
        stream = read_headers(facts, readers=1, metadata_enabled=True, timeout=10, cancelled=lambda: False,
                              reader=pool_reader, threads=4, admitted=admitted, idle_grace=0.5)
        results = [next(stream)]
        blocked.set()
        count = len(self.dispatches)
        released_at.append(time.monotonic() + 1.5)
        for result in stream:
            if blocked.is_set():
                dispatched_while_blocked.append(len(self.dispatches) - count)
            results.append(result)
        self.assertEqual(len(results), 16)
        self.assertEqual(set(dispatched_while_blocked) - {0}, set())
        # The paused reader was closed after the grace period and a new one started.
        self.assertEqual(len({pid for _, pid, _ in self.dispatches}), 2)

    def test_generator_close_and_cancellation_kill_every_multi_flight_reader(self):
        stream = read_headers((dict(canonical=n, metadata_state="pending", metadata={}) for n in
                               ["stall", "stall2", *(f"f{n}" for n in range(40))]),
                              readers=4, metadata_enabled=True, timeout=30, cancelled=lambda: False,
                              reader=pool_reader, threads=6)
        next(stream)
        self.assertLessEqual(len({pid for _, pid, _ in self.dispatches}), 4)
        stream.close()
        cancel = threading.Event()
        threading.Timer(0.8, cancel.set).start()
        outcomes(["stall", *(f"f{n}" for n in range(60))], readers=4, threads=6, timeout=30, cancelled=cancel.is_set)

    def test_thread_count_is_bounded(self):
        with self.assertRaises(ValueError):
            list(read_headers([], readers=1, metadata_enabled=True, timeout=1, cancelled=lambda: False,
                              threads=headers.MAX_HEADER_THREADS + 1))


if __name__ == "__main__":
    unittest.main()
