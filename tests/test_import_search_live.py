from __future__ import annotations
from backend.app.services.filesystem_cleanup import TemporaryDirectory, remove_tree

import multiprocessing
import os
import queue
import shutil
import struct
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services.import_search_catalog import Catalog, path_key
from backend.app.services.import_search_index import SearchIndexer, validate_config
from backend.app.services import import_search_live as live_module
from backend.app.services.import_search_live import MAX_EVENTS, refresh_deadline
from backend.app.services.import_search_transport import BatchSpool
from backend.app.services.import_search_watch import decode_notifications, watch_root
from backend.app.services.import_search_worker import scan_changes
from tests.header_reader_doubles import (  # noqa: F401 - run in spawned children
    blocked_watch, fast_identity_watch, sharing_locked_delta, slow_initial_scan, unsupported_watch,
)


def settings(path):
    return dict(roots=[dict(id="root", path=str(path), enabled=True)], formats=[".ndax"],
                metadata_enabled=False, refresh_hours=24, paused=False)


def fact(path):
    return dict(canonical=path_key(str(path)), path=str(path), name=Path(path).name, extension=".ndax",
        size=1, mtime_ns=1, modified_at="2026-01-01T00:00:00Z", recognition="recognized",
        metadata_state="disabled", metadata={}, metadata_version=0, supplier="Neware")


def wait_until(predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for search catalog state")


class PolicyTests(unittest.TestCase):
    def test_short_refresh_requires_boolean_acknowledgement(self):
        for hours in (1, 4, 12):
            config = settings("C:\\data")
            config["roots"][0]["refresh_hours"] = hours
            with self.assertRaisesRegex(ValueError, "Acknowledge"):
                validate_config(config)
            config["roots"][0]["network_load_acknowledged"] = "yes"
            with self.assertRaises(ValueError):
                validate_config(config)
            config["roots"][0]["network_load_acknowledged"] = True
            self.assertEqual(validate_config(config)["roots"][0]["refresh_hours"], hours)

    def test_default_and_staggered_deadline(self):
        config = settings("C:\\data")
        normalized = validate_config(config)
        self.assertEqual(normalized["roots"][0]["refresh_hours"], 24)
        self.assertFalse(normalized["roots"][0]["network_load_acknowledged"])
        stamp = "2026-01-01T00:00:00+00:00"
        base = datetime.fromisoformat(stamp).timestamp() + 86400
        deadline = refresh_deadline(config["roots"][0], config, dict(last_attempt=stamp))
        self.assertGreaterEqual(deadline, base)
        self.assertLess(deadline, base + 1800)
        self.assertEqual(deadline, refresh_deadline(config["roots"][0], config, dict(last_attempt=stamp)))
        self.assertIsNone(refresh_deadline(dict(id="root", refresh_hours=0), config, {}))

    def test_incomplete_listing_preserves_deltas_and_retry_across_restart(self):
        config = settings("first")
        config["roots"].append(dict(id="other", path="second", enabled=True))
        saved = {r["id"]: dict(r) for r in config["roots"]}

        class MemoryCatalog:
            def roots(self, **kwargs):
                return list(saved.values())

            def root_state(self, key, **values):
                saved[key].update(values)

        catalog = MemoryCatalog()

        def restart():
            indexer = SearchIndexer(catalog)
            indexer.config = config
            indexer.live.reconcile(False, start_watchers=False)
            return indexer

        with patch.object(live_module, "time") as clock:
            clock.monotonic.return_value = 100
            clock.time.return_value = 1000
            owner = restart()
            retry = owner.live.incomplete_scan("root", "before")
            catalog.root_state("root", status="needs_attention", **retry)
            self.assertEqual(retry["retry_after"], 1030)
            owner = restart()
            live = owner.live
            live.reconcile(True, start_watchers=False)
            live.reconcile(False, start_watchers=False)
            item = live.items["root"]
            item.update(state="connected", events={"one": "one.ndax"})
            live._recover("root", item)
            live._recover("other", live.items["other"])
            self.assertEqual(owner.pending, ["other"])
            self.assertFalse(live.can_scan("root"))
            self.assertEqual(live.take_changes("root"), ["one.ndax"])
            for delay in (120, 600, 86400, 86400):
                clock.monotonic.return_value = item["rescan_at"]
                live.tick(start_watchers=False)
                live.tick(start_watchers=False)
                self.assertEqual(owner.pending, ["other", "root"])
                self.assertEqual(live.incomplete_scan("root", "before")["retry_after"], 1000 + delay)
            # Reconnecting, including Every launch, bypasses the day-long
            # retry delay once. Repeating the failed walk still backs off.
            for trigger in ("connected", "overflow", "startup_catch_up"):
                failures = item["scan_failures"]
                if trigger == "connected":
                    live._connected("root", item)
                else:
                    live._recover("root", item, trigger)
                self.assertEqual(item["scan_failures"], failures)
                self.assertTrue(live.can_scan("root"))
                self.assertEqual(owner.pending, ["other", "root"])
                self.assertEqual(live.incomplete_scan("root", "before")["retry_after"], 87400)
            owner.refresh("root")
            owner.refresh("root")
            self.assertEqual(owner.pending, ["other", "root"])
            self.assertTrue(live.can_scan("root"))
            self.assertEqual(item["scan_failures"], 0)
            self.assertFalse(restart().live.cooling_down("root"))

    def test_only_complete_traversal_prunes_and_clears_backoff_even_with_bad_headers(self):
        from unittest.mock import Mock
        from backend.app.services import import_search_index as index

        config = settings("first")
        catalog = Mock()
        catalog.roots.return_value = []
        indexer = SearchIndexer(catalog, header_readers=0)
        indexer.config = config
        indexer.live.reconcile(False, start_watchers=False)
        item = indexer.live.items["root"]
        item.update(state="connected")
        with (patch.object(index, "multiprocessing"), patch.object(index, "background_jobs"),
              patch.object(index, "scan_spool"), patch.object(index, "BatchSpool"),
              patch.object(index, "Path"), patch.object(index, "receive") as read):
            for complete, warnings in ((False, 0), (True, 1), (True, 0)):
                read.side_effect = [dict(kind="traversed", complete=complete), dict(kind="done", warnings=warnings)]
                indexer._scan(config["roots"][0], config, indexer.epoch)
                state = catalog.root_state.call_args.kwargs
                self.assertEqual(state["status"], "ready" if complete and not warnings else "needs_attention")
                self.assertEqual(bool(state["retry_after"]), not complete)
                self.assertEqual(indexer.live.cooling_down("root"), not complete)
                self.assertEqual(catalog.reconcile.called, complete)
                self.assertEqual(item["state"], "connected")
                catalog.reconcile.reset_mock()

    def test_native_packet_validation(self):
        name = "deep\\source.ndax".encode("utf-16-le")
        self.assertEqual(decode_notifications(struct.pack("<III", 0, 1, len(name)) + name), ["deep\\source.ndax"])
        for name in ("..\\escape.ndax", "C:\\escape.ndax", "\\escape", ""):
            encoded = name.encode("utf-16-le")
            with self.assertRaises(ValueError):
                decode_notifications(struct.pack("<III", 0, 2, len(encoded)) + encoded)
        with self.assertRaises(ValueError):
            decode_notifications(b"short")


class _LiveCase(unittest.TestCase):
    """Shared folders, catalog and helpers; no tests of its own, so none run twice."""

    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "files"
        self.root.mkdir()
        self.config = settings(self.root)
        self.catalog = Catalog(self.base / "catalog.sqlite")
        self.catalog.sync_roots(self.config["roots"])
        self.catalog.root_state("root", generation="before")

    def tearDown(self):
        self.temporary.cleanup()

    def run_changes(self, names):
        # Producer is bounded by eight batches; consume concurrently.
        directory = self.base / "spool"
        directory.mkdir(exist_ok=True)
        messages = BatchSpool(str(directory))
        generation = str(uuid.uuid4())
        self.catalog.root_state("root", generation=generation)
        root = {**self.config["roots"][0], "changes": names, "generation": generation}
        thread = threading.Thread(target=scan_changes, args=(root, self.config, str(self.catalog.path), str(directory)))
        thread.start()
        try:
            while True:
                message = messages.get(10)
                if message["kind"] == "batch":
                    self.catalog.apply_batch("root", generation, message["facts"])
                elif message["kind"] in ("remove", "subtree"):
                    self.catalog.remove_scope("root", generation, message["canonical"], retain_current=message["kind"] == "subtree")
                elif message["kind"] == "done":
                    return message["recovery"]
        finally:
            thread.join(2)


class DeltaTests(_LiveCase):
    def test_deep_subtree_add_delete_and_other_roots_retained(self):
        folder = self.root / "nested"
        folder.mkdir()
        (folder / "one.ndax").write_bytes(b"one")
        (folder / "ignore.txt").write_text("ignored")
        self.assertFalse(self.run_changes(["nested", os.path.join("nested", "one.ndax")]))
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        roots = [*self.config["roots"], dict(id="overlap", path=str(folder), enabled=True)]
        self.catalog.sync_roots(roots)
        self.catalog.root_state("overlap", generation="other")
        self.catalog.apply_batch("overlap", "other", [fact(folder / "one.ndax")])
        remove_tree(folder)
        self.assertFalse(self.run_changes(["nested"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 0)
        with self.catalog.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 1)

    def test_outage_never_deletes_and_stale_generation_rejected(self):
        file = self.root / "retained.ndax"
        self.catalog.apply_batch("root", "before", [fact(file)])
        self.root.rmdir()
        self.assertTrue(self.run_changes(["retained.ndax"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        self.assertFalse(self.catalog.remove_scope("root", "stale", path_key(str(file))))

    def test_scope_prefix_is_literal_and_bounded(self):
        paths = [self.root / "a%" / "one.ndax", self.root / "another" / "two.ndax"]
        self.catalog.apply_batch("root", "before", [fact(p) for p in paths])
        self.catalog.remove_scope("root", "before", path_key(str(self.root / "a%")))
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        self.assertEqual(self.catalog.search(self.config)["items"][0]["name"], "two.ndax")

    def test_folder_replaced_by_file_prunes_descendants(self):
        folder = self.root / "group"
        self.catalog.apply_batch("root", "before", [fact(folder / "old.ndax")])
        folder.write_bytes(b"unsupported replacement")
        self.assertFalse(self.run_changes(["group"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 0)
        folder = self.root / "group.ndax"
        generation = self.catalog.roots()[0]["generation"]
        self.catalog.apply_batch("root", generation, [fact(folder / "old.ndax")])
        folder.write_bytes(b"supported replacement")
        self.assertFalse(self.run_changes(["group.ndax"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        self.assertEqual(self.catalog.search(self.config)["items"][0]["name"], "group.ndax")

    def test_subtree_stability_checks_share_settling_interval(self):
        folder = self.root / "bulk"
        folder.mkdir()
        for i in range(12):
            (folder / f"{i}.ndax").write_bytes(b"source")
        pauses = []
        elapsed = [0.0]
        def sleep(seconds):
            if seconds > 0.05:
                pauses.append(seconds)
            elapsed[0] += seconds
        with patch("backend.app.services.import_search_worker.time", wraps=time) as clock:
            clock.sleep.side_effect = sleep
            clock.monotonic.side_effect = lambda: elapsed[0]
            self.assertFalse(self.run_changes(["bulk"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 12)
        self.assertGreaterEqual(elapsed[0], 0.25)
        self.assertLess(len(pauses), 4, "Bulk stability must not sleep once per file")

    def test_rename_during_header_read_does_not_disconnect_monitor(self):
        from backend.app.services.import_search_worker import inspect_fact
        source = self.root / "old.ndax"
        source.write_bytes(b"source")
        self.config["metadata_enabled"] = True
        def rename(fact, metadata):
            source.rename(source.with_name("new.ndax"))
            return inspect_fact(fact, metadata)
        with patch("backend.app.services.import_search_worker.inspect_fact", side_effect=rename):
            self.assertFalse(self.run_changes(["old.ndax"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 0)
        self.config["metadata_enabled"] = False
        self.assertFalse(self.run_changes(["new.ndax"]))
        self.assertEqual(self.catalog.search(self.config)["total"], 1)

    def test_productive_bulk_headers_renew_watchdog_and_publish_partial_results(self):
        folder = self.root / "bulk"
        folder.mkdir()
        for i in range(20):
            (folder / f"{i}.ndax").write_bytes(b"source")
        self.config["metadata_enabled"] = True
        # Simulate 200 seconds of aggregate work, with each header taking ten
        # seconds: below the production 45-second individual-operation timeout.
        elapsed = [0]
        published = []
        class Recorder:
            def __init__(self, _directory):
                pass
            def put(self, message):
                published.append((elapsed[0], message))
        def inspect(value, metadata):
            self.assertEqual(published[-1][1]["kind"], "header")
            elapsed[0] += 10
            return {**value, "metadata_state": "ready"}
        with patch("backend.app.services.import_search_worker.BatchSpool", Recorder), patch(
            "backend.app.services.import_search_worker.inspect_fact", side_effect=inspect
        ):
            scan_changes({**self.config["roots"][0], "changes": ["bulk"]}, self.config,
                         str(self.catalog.path), str(self.base / "spool"))
        self.assertEqual(elapsed[0], 200)
        self.assertLessEqual(max(b[0] - a[0] for a, b in zip(published, published[1:])), 10)
        ready_batches = [(stamp, message) for stamp, message in published if message["kind"] == "batch"
                         and message["facts"][0]["metadata_state"] == "ready"]
        self.assertTrue(any(stamp < 200 for stamp, _message in ready_batches))
        self.assertEqual(sum(len(message["facts"]) for _stamp, message in ready_batches), 20)
        self.assertFalse(published[-1][1]["recovery"])


class LifecycleTests(_LiveCase):
    def setUp(self):
        super().setUp()
        # Spec 134 Part E: the real watchers still run; only the debounce windows
        # (0.4 s quiet, 2 s batch) shrink, so each change is published sooner.
        for name, value in (("QUIET_SECONDS", 0.05), ("BATCH_SECONDS", 0.25)):
            patcher = patch.object(live_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def monitored_indexer(self, **kwargs):
        # Wake the real monitor sooner for tests of subscriptions and file
        # events. Leave all scan deadlines, backoff and cancellation intact.
        indexer = SearchIndexer(self.catalog, **kwargs)
        wait = indexer.stop_event.wait
        self.enterContext(patch.object(indexer.stop_event, "wait",
                                       lambda timeout=None: wait(0.05 if timeout == 0.5 else timeout)))
        return indexer

    def test_failed_delta_catalog_write_requires_recovery(self):
        source = self.root / "changed.ndax"
        source.write_bytes(b"source")
        self.catalog.apply_batch("root", "before", [fact(self.root / "retained.ndax")])
        indexer = SearchIndexer(self.catalog)
        indexer.config = self.config
        indexer.live.items["root"] = dict(path=str(self.root), state="connected",
            events={"changed.ndax": "changed.ndax"}, changed=0, retry=0, recovery=False)
        with patch.object(self.catalog, "apply_batch", side_effect=OSError("injected write failure")):
            indexer.thread = threading.Thread(target=indexer._run, daemon=True)
            indexer.thread.start()
            try:
                wait_until(lambda: indexer.root_snapshots()[0]["monitor_state"] == "reconnecting")
                self.assertTrue(indexer.live.items["root"]["recovery"])
                self.assertEqual(self.catalog.search(self.config)["total"], 1)
                self.assertEqual(indexer.last_failure["type"], "OSError")
                self.assertNotIn("injected write failure", str(indexer.last_failure))
            finally:
                indexer.stop()

    def test_delta_selection_is_fair_between_busy_roots(self):
        indexer = SearchIndexer(self.catalog)
        indexer.config = {**self.config, "roots": [*self.config["roots"], dict(id="second", path=str(self.root), enabled=True)]}
        for key in ("root", "second"):
            indexer.live.items[key] = dict(state="connected", events={"one": "one.ndax"}, changed=0)
        served = []
        def delta(root, config, epoch, changes):
            served.append(root["id"])
            indexer.live.items["root"]["events"] = {"busy": "busy.ndax"}
            if len(served) == 4:
                indexer.stop_event.set()
        with patch.object(indexer, "_delta", side_effect=delta):
            indexer._run()
        self.assertEqual(served[:2], ["root", "second"])

    def test_manual_fallback_resume_reconciles_gap(self):
        config = {**self.config, "refresh_hours": 0}
        indexer = self.monitored_indexer()
        indexer.live.worker = unsupported_watch
        indexer.start(config)
        try:
            wait_until(lambda: indexer.root_snapshots()[0]["last_success"] is not None)
            indexer.configure({**config, "paused": True})
            (self.root / "missed.ndax").write_bytes(b"gap")
            indexer.configure(config)
            wait_until(lambda: self.catalog.search(config, query="missed")["total"] == 1)
        finally:
            indexer.stop()

    def test_subscription_limit_recovery_obeys_backoff(self):
        indexer = SearchIndexer(self.catalog)
        roots = [dict(id=str(n), path=str(self.root / str(n)), enabled=True) for n in range(9)]
        indexer.config = {**self.config, "roots": roots, "refresh_hours": 0}
        self.catalog.sync_roots(roots)
        for root in roots:
            indexer.live.items[root["id"]] = dict(path=root["path"], state="refresh_only",
                events={}, retry=0, failures=0, recovery=False, message=None)
        indexer.live.require_recovery("8", "retry")
        indexer.live.reconcile(False)
        self.assertEqual(indexer.live.items["8"]["state"], "reconnecting")
        self.assertNotIn("8", indexer.pending)
        indexer.live.items["8"]["retry"] = 0
        indexer.live.reconcile(False)
        self.assertEqual(indexer.live.items["8"]["state"], "refresh_only")
        self.assertIn("8", indexer.pending)

    def test_overflow_queues_reconciliation_and_preserves_results(self):
        from unittest.mock import Mock
        self.catalog.apply_batch("root", "before", [fact(self.root / "keep.ndax")])
        indexer = SearchIndexer(self.catalog)
        indexer.config = self.config
        messages = queue.Queue()
        overflow = threading.Event()
        overflow.set()
        process = Mock()
        process.is_alive.return_value = True
        item = dict(path=str(self.root), process=process, queue=messages, overflow=overflow,
            state="connected", events={"old": "old.ndax"}, changed=0, heartbeat=time.monotonic(),
            failures=0, retry=0, recovery=False, message=None)
        indexer.live.items["root"] = item
        with indexer.lock:
            indexer.live.tick()
        self.assertEqual(indexer.pending, ["root"])
        self.assertEqual(item["events"], {})
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        # Periodic refresh cannot queue healthy roots even if their scan is ancient.
        indexer.pending.clear()
        self.catalog.root_state("root", last_success="2020-01-01T00:00:00Z")
        indexer.refresh(due_only=True)
        self.assertEqual(indexer.pending, [])

    def test_events_retained_during_scan_and_bursts_have_bounded_delay(self):
        indexer = SearchIndexer(self.catalog)
        item = dict(state="connected", events={"new": "new.ndax"}, changed=time.monotonic(),
                    batch_started=time.monotonic() - 3)
        indexer.live.items["root"] = item
        # Scanner never takes events while it is executing _scan. They stay in
        # the monitor's dictionary and are replayed on its next _run iteration.
        indexer.active_root = "root"
        self.assertEqual(item["events"], {"new": "new.ndax"})
        indexer.active_root = None
        self.assertEqual(indexer.live.take_changes("root"), ["new.ndax"])
        self.assertFalse(item["events"])

    def test_unsupported_and_scheduler_without_search_open(self):
        indexer = self.monitored_indexer()
        indexer.live.worker = unsupported_watch
        indexer.start(self.config)
        try:
            wait_until(lambda: indexer.root_snapshots()[0].get("monitor_state") == "refresh_only")
            wait_until(lambda: indexer.root_snapshots()[0]["last_success"] is not None)
            state = indexer.root_snapshots()[0]
            self.assertIsNotNone(state["next_refresh"])
            # Advance only the scheduler's wall clock; no search request is made.
            stamp = state["last_success"]
            with patch("backend.app.services.import_search_live.time.time", return_value=time.time() + 90000):
                wait_until(lambda: indexer.root_snapshots()[0]["last_success"] != stamp)
        finally:
            indexer.stop()

    def test_watch_timeout_retains_catalog_and_stop_is_bounded(self):
        self.catalog.apply_batch("root", "before", [fact(self.root / "keep.ndax")])
        indexer = SearchIndexer(self.catalog, timeout=0.3)
        indexer.live.worker = blocked_watch
        indexer.start(self.config)
        try:
            wait_until(lambda: indexer.root_snapshots()[0].get("monitor_state") == "reconnecting")
            self.assertEqual(self.catalog.search(self.config)["total"], 1)
        finally:
            start = time.monotonic()
            indexer.stop()
            self.assertLess(time.monotonic() - start, 3)

    @unittest.skipUnless(os.name == "nt", "Native Windows acceptance")
    def test_native_events_during_scan_are_replayed(self):
        release = multiprocessing.get_context("spawn").Event()
        indexer = self.monitored_indexer(worker=partial(slow_initial_scan, release=release))
        indexer.start(self.config)
        try:
            wait_until(lambda: indexer.root_snapshots()[0]["status"] == "scanning")
            (self.root / "during-scan.ndax").write_bytes(b"arrived")
            def queued():
                with indexer.lock:
                    return "during-scan.ndax" in indexer.live.items["root"]["events"]
            wait_until(queued)
            release.set()
            wait_until(lambda: self.catalog.search(self.config, query="during-scan")["total"] == 1)
            self.assertIsNotNone(indexer.root_snapshots()[0]["last_success"])
        finally:
            release.set()
            indexer.stop()

    @unittest.skipUnless(os.name == "nt", "Native Windows acceptance")
    def test_native_root_rename_replacement_detected_and_reconciled(self):
        indexer = self.monitored_indexer()
        indexer.live.worker = fast_identity_watch
        indexer.start(self.config)
        try:
            wait_until(lambda: indexer.root_snapshots()[0]["last_success"] is not None)
            initial = indexer.root_snapshots()[0]["last_success"]
            self.root.rename(self.base / "moved")
            self.root.mkdir()
            (self.root / "replacement.ndax").write_bytes(b"replacement")
            wait_until(lambda: indexer.root_snapshots()[0]["monitor_state"] == "reconnecting")
            # Production retry is >=30s; advance the native test's retry deadline only.
            with indexer.lock:
                indexer.live.items["root"]["retry"] = 0
            wait_until(lambda: self.catalog.search(self.config, query="replacement")["total"] == 1)
            wait_until(lambda: indexer.root_snapshots()[0]["last_success"] != initial)
            self.assertNotEqual(indexer.root_snapshots()[0]["last_success"], initial)
        finally:
            indexer.stop()

    @unittest.skipUnless(os.name == "nt", "Native Windows acceptance")
    def test_native_notifications_deep_rename_delete_pause_resume(self):
        indexer = self.monitored_indexer()
        indexer.start(self.config)
        def wait_state(predicate):
            try:
                wait_until(predicate)  # Keep the original 12-second deadline.
            except AssertionError as error:
                with indexer.lock:
                    detail = dict(roots=indexer.root_snapshots(), active=indexer.active_root,
                                  pending=list(indexer.pending),
                                  events={key: dict(item['events']) for key,item in indexer.live.items.items()},
                                  worker_alive=indexer.process.is_alive() if indexer.process else None,
                                  failure=indexer.last_failure)
                raise AssertionError(f"{error}; native search state: {detail}") from error
        try:
            wait_state(lambda: indexer.root_snapshots()[0].get("monitor_state") == "connected")
            wait_state(lambda: indexer.root_snapshots()[0]["last_success"] is not None)
            initial_scan = indexer.root_snapshots()[0]["last_success"]
            folder = self.root / "deep" / "nested"
            folder.mkdir(parents=True)
            source = folder / "new.ndax"
            source.write_bytes(b"source")
            wait_state(lambda: self.catalog.search(self.config, query="new.ndax")["total"] == 1)
            renamed = source.with_name("renamed.ndax")
            source.rename(renamed)
            wait_state(lambda: self.catalog.search(self.config, query="renamed.ndax")["total"] == 1
                       and self.catalog.search(self.config, query="new.ndax")["total"] == 0)
            renamed.unlink()
            wait_state(lambda: self.catalog.search(self.config)["total"] == 0)
            # Healthy changes never require a full-root scan.
            self.assertEqual(indexer.root_snapshots()[0]["last_success"], initial_scan)
            indexer.configure({**self.config, "paused": True})
            self.assertEqual(indexer.root_snapshots()[0]["monitor_state"], "paused")
            (folder / "during-pause.ndax").write_bytes(b"pause")
            indexer.configure(self.config)
            wait_state(lambda: self.catalog.search(self.config, query="during-pause")["total"] == 1)
        finally:
            indexer.stop()

    @unittest.skipUnless(os.name == "nt", "Native Windows acceptance")
    def test_native_delta_publication_sharing_lock_keeps_subscription_and_all_changes(self):
        # Run every original create/rename/delete/pause/resume assertion, with
        # its original 12-second wait, despite one genuine sharing violation in
        # each delta worker. No full-root recovery or timing extension is allowed.
        with patch("backend.app.services.import_search_index.scan_changes", sharing_locked_delta):
            self.test_native_notifications_deep_rename_delete_pause_resume()


if __name__ == "__main__":
    unittest.main()
