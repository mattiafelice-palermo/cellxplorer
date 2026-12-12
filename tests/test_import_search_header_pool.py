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
from tests.header_reader_doubles import pool_reader  # noqa: E402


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
        closed = threading.Event()
        dispatched_while_blocked = []
        trace = headers.trace
        now = [time.monotonic()]

        def observe(event, **details):
            if event == "header_idle_reader_closed":
                closed.set()
                blocked.clear()
            trace(event, **details)

        def admitted():
            if blocked.is_set():
                now[0] += 0.1
                self.assertLess(now[0] - start, 10, "idle reader never retired")
            return not blocked.is_set()

        facts = (dict(canonical=f"f{n:02d}", metadata_state="pending", metadata={}) for n in range(16))
        stream = read_headers(facts, readers=1, metadata_enabled=True, timeout=10, cancelled=lambda: False,
                              reader=pool_reader, threads=4, admitted=admitted, idle_grace=0.5)
        results = [next(stream)]
        blocked.set()
        count = len(self.dispatches)
        start = now[0]
        with patch.object(headers, "trace", observe), patch.object(headers, "time", wraps=time) as clock:
            clock.monotonic.side_effect = lambda: now[0]
            for result in stream:
                if blocked.is_set():
                    dispatched_while_blocked.append(len(self.dispatches) - count)
                results.append(result)
        self.assertTrue(closed.is_set())
        self.assertGreaterEqual(now[0] - start, 0.5)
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
        # Wait for a real result with the stalled file still outstanding.
        names = ["stall", *(f"f{n}" for n in range(60))]
        facts = (dict(canonical=n, metadata_state="pending", metadata={}) for n in names)
        stream = read_headers(facts, readers=4, metadata_enabled=True, timeout=30,
                              cancelled=cancel.is_set, reader=pool_reader, threads=6)
        first = next(stream)
        cancel.set()
        remaining = list(stream)
        self.assertEqual(first["metadata_state"], "ready")
        self.assertLess(1 + len(remaining), len(names))
        self.assertNotIn("stall", [row["canonical"] for row in [first, *remaining]])

    def test_cancel_after_reader_launch_stops_before_sending_the_request(self):
        with patch.object(BatchSpool, "put", side_effect=AssertionError("sent after cancellation")):
            results = outcomes(["one"], readers=1, cancelled=lambda: bool(self.dispatches))
        self.assertEqual([name for name, _, _ in self.dispatches], ["one"])
        self.assertEqual(results, [])

    def test_thread_count_is_bounded(self):
        with self.assertRaises(ValueError):
            list(read_headers([], readers=1, metadata_enabled=True, timeout=1, cancelled=lambda: False,
                              threads=headers.MAX_HEADER_THREADS + 1))


if __name__ == "__main__":
    unittest.main()
