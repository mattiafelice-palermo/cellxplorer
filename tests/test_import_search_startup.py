"""Spec 137. Deterministic launches, no service thread, network or native subscriptions."""
from __future__ import annotations

import os
import queue
import sqlite3
import threading
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services import import_search_index as index, import_search_live as live
from backend.app.services import import_search_worker as worker, process_priority
from backend.app.services.filesystem_cleanup import TemporaryDirectory
from backend.app.services.import_search_catalog import Catalog, METADATA_VERSION

DAY = 86400


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.enterContext(patch.object(live, "time", SimpleNamespace(
            time=lambda: self.now, monotonic=lambda: self.now)))
        self.root = dict(id="a", path="C:\\synthetic", enabled=True, refresh_hours=0, startup_reuse_hours=24)
        self.config = dict(index.DEFAULT_CONFIG, roots=[self.root])
        self.rows = {"a": dict(self.root, last_success=stamp(100), status="ready", scan_policy=live.scan_policy(self.config))}
        self.catalog = SimpleNamespace(path="isolated", roots=lambda **kw: [dict(row) for row in self.rows.values()],
                                       root_state=lambda key, **kw: self.rows[key].update(kw))

    def launch(self, kind="connected"):
        self.owner = index.SearchIndexer(self.catalog, header_readers=0, timeout=100 * DAY)
        self.owner.config = self.config
        self.live = self.owner.live
        self.live.reconcile(False, start_watchers=False)
        for item in self.live.items.values():
            item.update(process=Mock(is_alive=lambda: True), queue=queue.Queue(), heartbeat=self.now,
                        overflow=threading.Event(), stop=threading.Event())
            item["queue"].close = item["queue"].cancel_join_thread = lambda: None
            item["queue"].put(dict(kind=kind))
        self.tick()

    def tick(self):
        self.live.tick(start_watchers=False)

    def test_settings_legacy_and_roundtrip(self):
        db = Mock()
        db.get.return_value = SimpleNamespace(value='{"roots":[{"id":"a","path":"C:/synthetic"}]}')
        self.assertEqual(index.load_config(db)["roots"][0]["startup_reuse_hours"], 0)
        for hours in (24, 72, 168, 0):
            index.save_config(db, dict(self.config, roots=[dict(self.root, startup_reuse_hours=hours)]))
            legacy = dict(self.root)
            del legacy["startup_reuse_hours"]
            index.save_config(db, dict(self.config, roots=[legacy], paused=True))
            self.assertEqual(index.load_config(db)["roots"][0]["startup_reuse_hours"], hours)
        for invalid in (-1, 1, 12, 72.5, True, None, "24"):
            with self.assertRaises(ValueError):
                index.validate_config(dict(self.config, roots=[dict(self.root, startup_reuse_hours=invalid)]))

    def test_repeated_launch_delta_and_exact_expiry(self):
        self.config["roots"].append(dict(self.root, id="b", path="D:/second", startup_reuse_hours=0))
        self.rows["b"] = dict(self.rows["a"], **self.config["roots"][1])
        for self.now in (100, 100 + DAY - 1):
            self.launch()
            self.assertEqual(self.owner.pending, ["b"])
            self.assertEqual(self.owner.root_snapshots()[0]["startup_catch_up"], stamp(100 + DAY))
        self.live.items["a"]["queue"].put(dict(kind="changes", paths=["live.ndax"]))
        self.tick()
        self.now += 1
        self.assertEqual(self.live.take_changes("a"), ["live.ndax"])
        self.tick()
        self.tick()
        self.assertEqual(self.owner.pending, ["b", "a"])
        self.owner.pending.clear()
        self.now += DAY
        self.tick()
        self.assertEqual(self.owner.pending, [])
        self.now = 100 + DAY
        self.launch()
        self.assertCountEqual(self.owner.pending, ["a", "b"])

    def test_recovery_and_fallback_override_reuse(self):
        for status in ("queued", "offline", "scanning", "paused"):
            self.rows["a"]["status"] = status
            self.launch()
            self.assertEqual(self.owner.pending, ["a"])
        self.rows["a"]["status"] = "ready"
        with patch.object(live.catalog, "METADATA_VERSION", METADATA_VERSION + 1):
            self.launch()
            self.assertEqual(self.owner.pending, ["a"])
        self.launch()
        self.live.items["a"]["overflow"].set()
        self.tick()
        self.assertEqual(self.owner.pending, ["a"])
        self.rows["a"]["scan_policy"] = live.scan_policy(self.config)
        self.launch()
        self.live.items["a"]["queue"].put(dict(kind="failed"))
        self.tick()
        self.assertEqual(self.rows["a"]["status"], "offline")
        self.launch()
        self.assertEqual(self.owner.pending, ["a"])
        self.rows["a"]["status"] = "ready"
        self.rows["a"]["scan_policy"] = live.scan_policy(self.config)
        self.launch("unsupported")
        self.assertEqual(self.owner.pending, [])
        self.root.update(refresh_hours=1, network_load_acknowledged=True)
        self.now += 7200
        self.tick()
        self.assertEqual(self.owner.pending, ["a"])

    def test_pause_resume_and_disabled_root(self):
        self.launch()
        self.config["paused"] = True
        self.tick()
        self.assertFalse(self.live.can_scan("a"))
        self.config["paused"] = False
        item = self.live.items["a"]
        item.update(process=Mock(is_alive=lambda: True))
        item["queue"].put(dict(kind="connected"))
        self.tick()
        self.assertEqual(self.owner.pending, ["a"])
        self.root["enabled"] = False
        self.launch()
        self.assertFalse(self.live.items)
        self.assertFalse(self.owner.pending)

    def test_manual_success_satisfies_catch_up(self):
        self.launch()
        self.owner.refresh()
        self.owner.refresh("a")
        self.assertEqual(self.owner.pending, ["a"])
        self.owner.pending.clear()
        with (patch.object(index, "multiprocessing"), patch.object(index, "background_jobs"),
              patch.object(index, "scan_spool"), patch.object(index, "BatchSpool"),
              patch.object(index, "Path"), patch.object(index, "receive") as read):
            self.catalog.reconcile = Mock()
            read.side_effect = [dict(kind="traversed", complete=True), dict(kind="done", warnings=0)]
            self.owner._scan(self.root, self.config, self.owner.epoch)
        self.now += DAY
        self.tick()
        self.assertEqual(self.owner.pending, [])
        self.assertIsNone(self.owner.root_snapshots()[0]["startup_catch_up"])

    def test_local_walk_reuses_headers_and_finds_closed_interval_file_once(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        source = base / "source"
        source.mkdir()
        (source / "existing.ndax").write_bytes(b"fixture")
        self.root.update(path=str(source), startup_reuse_hours=0)
        # Keep the real catalog SQL and the worker's separate connection without
        # waiting for a disk sync per published batch. Hold the database open.
        uri = "file:startup137?mode=memory&cache=shared"
        self.enterContext(closing(sqlite3.connect(uri, uri=True)))
        memory = SimpleNamespace(connect=lambda *a, **kw: sqlite3.connect(uri, uri=True),
                                 Row=sqlite3.Row, OperationalError=sqlite3.OperationalError)
        self.enterContext(patch.object(live.catalog, "sqlite3", memory))
        self.enterContext(patch.object(worker, "sqlite3", memory))
        self.catalog = Catalog(base / "catalog.sqlite")
        self.catalog.sync_roots([self.root])
        counts = [0, 0]

        def inspect(fact, enabled):
            counts[1] += 1
            return dict(fact, metadata_state="ready", metadata_version=METADATA_VERSION)

        def publish(frame):
            if frame["kind"] == "batch":
                self.catalog.apply_batch("a", "test", frame["facts"])
            elif frame["kind"] == "traversed":
                self.assertTrue(frame["complete"])
                (base / "traversal.ack").touch()

        def run_pending():
            while self.owner.pending:
                self.assertEqual(self.owner.pending.pop(), "a")
                counts[0] += 1
                self.catalog.root_state("a", generation="test")
                worker.scan_root(dict(self.root, generation="test"), self.config, str(self.catalog.path), str(base))
                self.catalog.root_state("a", status="ready", last_success=stamp(self.now), scan_policy=live.scan_policy(self.config))

        with (patch.object(process_priority, "install_parent_death_watchdog"),
              patch.object(process_priority, "apply_background_process_priority"),
              patch.object(worker, "logging"), patch.object(worker, "inspect_fact", inspect),
              patch.object(worker, "BatchSpool", lambda _: SimpleNamespace(put=publish))):
            self.launch()
            run_pending()
            self.launch()
            run_pending()
            self.assertEqual(counts, [2, 1])
            (source / "added.ndax").write_bytes(b"added")
            self.root["startup_reuse_hours"] = 24
            self.launch()
            run_pending()
            self.assertEqual(counts, [2, 1])
            self.assertEqual(self.catalog.search(self.config)["total"], 1)
            self.now += DAY
            self.tick()
            run_pending()
            self.tick()
            run_pending()
            self.assertEqual(counts, [3, 2])
            self.assertEqual(self.catalog.search(self.config)["total"], 2)
