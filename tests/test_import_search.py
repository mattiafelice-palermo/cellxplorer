from __future__ import annotations
from backend.app.services.filesystem_cleanup import TemporaryDirectory

import json
import os
import queue
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("CELLXPLORER_DATA", str(Path(__file__).resolve().parents[1] / ".test-cellxplorer"))
from backend.app.services.import_search_catalog import Catalog, path_key, recover_catalog
from backend.app.services.import_search_index import SearchIndexer, validate_config
from backend.app.services.import_search_transport import BatchSpool
from backend.app.services import import_search_worker as worker
from backend.app.services import import_search_index
from tests.import_search_parity_support import ScanEvents


def config(path: str = "C:\\cycling", **values):
    return dict(roots=[dict(id="root", path=path, enabled=True)], formats=[".ndax", ".mpr", ".xlsx"],
                metadata_enabled=True, refresh_hours=24, paused=False, **values)


def fact(path="C:\\cycling\\abc.ndax", **values):
    return dict(canonical=path_key(path), path=path, name=Path(path.replace("\\", "/")).name,
                extension=Path(path).suffix, size=1, mtime_ns=1, modified_at="2026-01-01T00:00:00Z",
                recognition="recognized", metadata_state="ready", metadata_version=1,
                supplier="Neware", metadata={"barcode": "CELL_2370", "remarks": "Äccent % literal"}, **values)


def blocked_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    spool.put(dict(kind="progress", discovered=1))
    while True:
        time.sleep(1)


def transfer_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    for index in range(1000):
        spool.put(dict(kind="batch", discovered=index + 1,
                       facts=[fact(f"C:\\cycling\\{index}.ndax") for _ in range(128)]))


def blocked_header_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    if "resume_after" not in root:
        facts = [fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(150)]
        for item in facts:
            item["metadata_state"] = "pending"
        spool.put(dict(kind="batch", facts=facts, discovered=150))
        spool.put(dict(kind="traversed", complete=True, discovered=150))
        spool.put(dict(kind="header", fact=facts[0]))
        while True:
            time.sleep(1)
    else:
        spool.put(dict(kind="batch", facts=[fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(1, 150)]))
        spool.put(dict(kind="done", warnings=0))


def crashed_header_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    if "resume_after" not in root:
        facts = [fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(3)]
        for item in facts:
            item["metadata_state"] = "pending"
        spool.put(dict(kind="batch", facts=facts, discovered=3))
        spool.put(dict(kind="traversed", complete=True, discovered=3))
        spool.put(dict(kind="header", fact=facts[0]))
        os._exit(1)
    else:
        spool.put(dict(kind="batch", facts=[fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(1, 3)]))
        spool.put(dict(kind="done", warnings=0))


def completed_worker(root, settings, catalog, directory):
    spool = BatchSpool(directory)
    spool.put(dict(kind="batch", facts=[fact(f"C:\\cycling\\{i:03d}.ndax") for i in range(150)], discovered=150))
    spool.put(dict(kind="traversed", complete=True, discovered=150))
    spool.put(dict(kind="done", warnings=0))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.catalog = Catalog(Path(self.temporary.name) / "catalog.sqlite")
        self.config = config()
        self.catalog.sync_roots(self.config["roots"])
        self.catalog.root_state("root", generation="one")

    def tearDown(self):
        self.temporary.cleanup()

    def test_pending_count_excludes_unsupported_entries(self):
        supported = fact("C:\\cycling\\supported.mpr")
        supported["metadata_state"] = "pending"
        unsupported = fact("C:\\cycling\\unsupported.xlsx")
        unsupported.update(recognition="unsupported", metadata_state="pending")
        self.catalog.apply_batch("root", "one", [supported, unsupported])

        state = self.catalog.roots()[0]
        self.assertEqual(state["count"], 1)
        self.assertEqual(state["pending"], 1)
        self.assertEqual(state["excluded"], 1)
        self.assertEqual(state["metadata_ready"], 0)
        self.assertEqual(state["metadata_unavailable"], 0)

    def test_attention_groups_each_file_under_one_reason_and_pages_without_contents(self):
        # Spec 129 F.
        items = []
        for index in range(3):
            item = fact(f"C:\\cycling\\locked_{index}.xlsx")
            item.update(recognition="pending", metadata_state="unavailable")
            items.append(item)
        header = fact("C:\\cycling\\header.ndax")
        header.update(metadata_state="unavailable")
        excluded = fact("C:\\cycling\\summary.xlsx")
        excluded.update(recognition="unsupported", metadata_state="unavailable")
        waiting = fact("C:\\cycling\\waiting.mpr")
        waiting.update(metadata_state="pending")
        ready = fact("C:\\cycling\\ready.ndax")
        disabled = fact("C:\\cycling\\disabled.ndax")
        disabled.update(metadata_state="disabled")
        self.catalog.apply_batch("root", "one", [*items, header, excluded, waiting, ready, disabled])

        result = self.catalog.attention("root")
        self.assertEqual(result["totals"], {"unreadable": 3, "metadata_unavailable": 1, "damaged": 0, "excluded": 1, "pending": 1, "online_only": 0})
        self.assertEqual(result["files"], [])
        # The location summary counts unreadable files once, not also as pending.
        self.assertEqual(self.catalog.roots()[0]["pending"], 1)

        page = self.catalog.attention("root", "unreadable", offset=1, limit=1)
        self.assertEqual(page["total"], 3)
        self.assertEqual([item["name"] for item in page["files"]], ["locked_1.xlsx"])
        self.assertEqual(set(page["files"][0]), {"path", "name", "extension", "size", "modified_at"})
        self.assertEqual(self.catalog.attention("root", "excluded")["files"][0]["name"], "summary.xlsx")
        self.assertEqual(self.catalog.attention("other")["totals"]["unreadable"], 0)
        with self.assertRaises(ValueError):
            self.catalog.attention("root", "everything")

    def test_gcpl_upgrade_expires_only_stale_mass_and_search_text(self):
        item = fact(r"C:\cycling\units.mpr")
        item.update(extension=".mpr", metadata={"technique": "GCPL", "active_mass_mg": "12345.6"})
        self.catalog.apply_batch("root", "one", [item])
        with self.catalog.connect() as db:
            db.execute("PRAGMA user_version=3")
        with Catalog(self.catalog.path).connect() as db:
            entry = db.execute("SELECT * FROM entries").fetchone()
            self.assertEqual(entry["metadata_state"], "pending")
            self.assertEqual(entry["metadata_version"], 0)
            self.assertNotIn("12345.6", entry["search_text"])
            self.assertIn("GCPL", entry["metadata_json"])
            self.assertNotIn("active_mass_mg", entry["metadata_json"])

    def test_upgrade_rescreens_recognized_maccor_channels_and_refreshes_export_metadata(self):
        items = [fact(r"C:\cycling\stop.003"), fact(r"C:\cycling\data.xlsx"), fact(r"C:\cycling\neware.xlsx")]
        items[0].update(extension=".NNN", supplier="Maccor", metadata_state="disabled")
        items[1].update(supplier="Maccor")
        self.catalog.apply_batch("root", "one", items)
        with self.catalog.connect() as db:
            db.execute("PRAGMA user_version=5")
        with Catalog(self.catalog.path).connect() as db:
            result = {r["name"]: (r["recognition"], r["metadata_state"]) for r in db.execute("SELECT * FROM entries")}
        self.assertEqual(result, {"stop.003": ("pending", "pending"), "data.xlsx": ("recognized", "pending"),
                                  "neware.xlsx": ("recognized", "ready")})

    def test_upgrade_refreshes_only_previously_missing_maccor_masses(self):
        items = [fact(r"C:\cycling\missing.060"), fact(r"C:\cycling\labelled.txt"), fact(r"C:\cycling\neware.xlsx")]
        items[0].update(extension=".NNN", supplier="Maccor")
        items[1].update(supplier="Maccor", metadata={"active_mass_mg": 12})
        self.catalog.apply_batch("root", "one", items)
        with self.catalog.connect() as db:
            db.execute("PRAGMA user_version=6")
        with Catalog(self.catalog.path).connect() as db:
            states = dict(db.execute("SELECT name, metadata_state FROM entries"))
        self.assertEqual(states, {"missing.060": "pending", "labelled.txt": "ready", "neware.xlsx": "ready"})

    def test_upgrade_retries_old_mpr_and_workbook_exclusions_once(self):
        items = [fact("C:\\cycling\\old-mb.mpr"), fact("C:\\cycling\\known.mpr"),
                 fact("C:\\cycling\\known.ndax"), fact("C:\\cycling\\unsupported.xlsx")]
        for i in (0, 3):
            items[i].update(recognition="unsupported", metadata_state="unavailable", metadata_version=2)
        self.catalog.apply_batch("root", "one", items)
        with self.catalog.connect() as db:
            before = {row["name"]: dict(row) for row in db.execute("SELECT * FROM entries")}
            db.execute("PRAGMA user_version=2")
        upgraded = Catalog(self.catalog.path)
        with upgraded.connect() as db:
            after = {row["name"]: dict(row) for row in db.execute("SELECT * FROM entries")}
        for name in ("known.mpr", "known.ndax"):
            self.assertEqual(before[name], after[name])
        for name in ("old-mb.mpr", "unsupported.xlsx"):
            self.assertEqual(after[name]["recognition"], "pending")
            self.assertEqual(after[name]["metadata_version"], 0)
        # An MB that is still unsupported under the new reader is not retried
        # again on every catalog open.
        with upgraded.connect() as db:
            db.execute("UPDATE entries SET recognition='unsupported', metadata_version=2 WHERE name='old-mb.mpr'")
        reopened = Catalog(self.catalog.path)
        with reopened.connect() as db:
            self.assertEqual(db.execute("SELECT recognition FROM entries WHERE name='old-mb.mpr'").fetchone()[0], "unsupported")

    def test_literal_unicode_metadata_and_filters(self):
        self.catalog.apply_batch("root", "one", [fact(), fact("C:\\cycling\\ÄCCENT%.mpr")])
        for query in ("cell_2370", "2370", "äccent", "%", "a", "bc", '"', "never_matches"):
            result = self.catalog.search(self.config, query=query)
            expected = 0 if query in ('"', "never_matches") else 1 if query == "bc" else 2
            self.assertEqual(result["total"], expected, query)
        self.assertEqual(self.catalog.search(self.config, query="abc", extension=".mpr")["total"], 0)
        self.config["metadata_enabled"] = False
        self.assertEqual(self.catalog.search(self.config, query="2370")["total"], 0)
        result = self.catalog.search(self.config, query="äccent")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["metadata"], {})

    def test_overlap_remove_and_normalize(self):
        roots = [*self.config["roots"], dict(id="nested", path="C:\\cycling\\nested", enabled=True)]
        self.config["roots"] = roots
        self.catalog.sync_roots(roots)
        self.catalog.root_state("nested", generation="two")
        item = fact("C:\\cycling\\nested\\a.ndax")
        self.catalog.apply_batch("root", "one", [item])
        self.catalog.apply_batch("nested", "two", [item])
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        self.assertEqual(self.catalog.search(self.config)["items"][0]["root_id"], "nested")
        self.catalog.sync_roots(roots[1:])
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        self.assertEqual(path_key("C:/Cycling/a.ndax"), path_key("c:\\cycling\\a.ndax"))

    def test_generation_reconcile_and_redirect(self):
        self.catalog.apply_batch("root", "one", [fact(), fact("C:\\cycling\\gone.ndax")])
        self.catalog.root_state("root", generation="two")
        self.assertFalse(self.catalog.apply_batch("root", "one", [fact("C:\\cycling\\late.ndax")]))
        self.catalog.apply_batch("root", "two", [fact()])
        self.assertEqual(self.catalog.search(self.config)["total"], 2)  # Partial scan retains unseen files.
        self.catalog.reconcile("root", "two")
        self.assertEqual(self.catalog.search(self.config)["total"], 1)
        self.catalog.sync_roots([dict(id="root", path="C:\\different", enabled=True)])
        self.assertEqual(self.catalog.search(self.config)["total"], 0)

    def test_search_never_reads_source_files_and_handles_concurrent_removal(self):
        self.catalog.apply_batch("root", "one", [fact()])
        with patch.object(os, "stat", side_effect=AssertionError("source IO")), patch.object(worker, "inspect_fact", side_effect=AssertionError("header")):
            self.assertEqual(self.catalog.search(self.config)["total"], 1)
        def mutate():
            for _ in range(30):
                self.catalog.sync_roots([])
                self.catalog.sync_roots(self.config["roots"])
                self.catalog.root_state("root", generation="one")
                self.catalog.apply_batch("root", "one", [fact()])
        thread = threading.Thread(target=mutate)
        thread.start()
        for _ in range(40):
            self.assertIn(self.catalog.search(self.config)["total"], (0, 1))
        thread.join()

    def test_portable_fallback(self):
        self.catalog.apply_batch("root", "one", [fact()])
        self.catalog.fts = False
        self.assertEqual(self.catalog.search(self.config, query="2370")["total"], 1)

    def test_xlsx_recognition_does_not_depend_on_optional_metadata(self):
        from backend.app.services import neware_excel, parsing
        item = fact("C:\\cycling\\a.xlsx")
        with patch.object(neware_excel, "validate_supported_workbook", side_effect=neware_excel.UnsupportedNewareExcelError("Unsupported")), patch.object(parsing, "read_header_metadata", side_effect=AssertionError("optional")), patch.object(os, "stat", return_value=type("Stat", (), dict(st_size=1, st_mtime_ns=1))()):
            self.assertEqual(worker.inspect_fact(item, False)["recognition"], "unsupported")
        with patch.object(neware_excel, "validate_supported_workbook"), patch.object(parsing, "read_header_metadata", return_value={"error": "conversion failure"}), patch.object(os, "stat", return_value=type("Stat", (), dict(st_size=1, st_mtime_ns=1))()):
            result = worker.inspect_fact(item, True)
            self.assertEqual(result["recognition"], "recognized")
            self.assertEqual(result["metadata_state"], "unavailable")

    def test_changed_or_missing_source_cannot_publish_unvalidated_metadata(self):
        from backend.app.services import parsing
        for final_stat in (OSError("offline"), type("Stat", (), dict(st_size=2, st_mtime_ns=2))()):
            with patch.object(parsing, "read_header_metadata", return_value={"barcode": "UNVALIDATED"}), patch.object(os, "stat", **({"side_effect": final_stat} if isinstance(final_stat, Exception) else {"return_value": final_stat})):
                result = worker.inspect_fact(fact(), True)
            self.assertEqual(result["metadata"], {})
            self.assertEqual(result["metadata_version"], 0)
            self.assertEqual(result["metadata_state"], "unavailable")
            self.assertEqual(result["recognition"], "recognized")

    def test_spool_ignores_partial_frame(self):
        directory = Path(self.temporary.name) / "spool"
        directory.mkdir()
        (directory / "000000000000.tmp").write_text('{"unfinished":', encoding="utf-8")
        spool = BatchSpool(str(directory))
        with self.assertRaises(queue.Empty):
            spool.get(0.01)
        spool.put({"kind": "done"})
        self.assertEqual(spool.get(0.1), {"kind": "done"})

    def pause_during_transfer(self, indexer, events):
        # A loaded Windows spawn can exceed the silence watchdog before the
        # first frame. Exercise cancellation after delivery, on a real clock.
        # The separate stalled-header test drives the watchdog past expiry.
        self.addCleanup(indexer.stop)
        with patch.object(import_search_index, "time", wraps=time) as clock:
            clock.monotonic.return_value = time.monotonic()
            indexer.start(self.config)
            indexer.refresh()
            self.assertTrue(events.transferring.wait(10))
            self.assertIsNotNone(indexer.process)
            self.assertTrue(indexer.process.is_alive())
            start = time.monotonic()
            offset = start - clock.monotonic()
            clock.monotonic.side_effect = lambda: time.monotonic() - offset
            indexer.configure({**self.config, "paused": True})
        return start

    def test_blocked_worker_cancel_and_subsequent_scan(self):
        events = ScanEvents(self.catalog)
        indexer = SearchIndexer(self.catalog, monitoring=False, timeout=2, worker=blocked_worker)
        start = self.pause_during_transfer(indexer, events)
        self.assertLess(time.monotonic() - start, 2.5)
        indexer.worker = completed_worker
        indexer.timeout = 45
        indexer.configure(self.config)
        events.terminal(60)
        indexer.stop()
        self.assertEqual(self.catalog.search(self.config)["total"], 150)
        self.assertEqual(self.catalog.roots()[0]["status"], "ready")
        self.assertFalse(indexer.thread.is_alive())

    def test_cancel_during_large_transfer_is_bounded(self):
        events = ScanEvents(self.catalog)
        indexer = SearchIndexer(self.catalog, monitoring=False, timeout=3, worker=transfer_worker)
        start = self.pause_during_transfer(indexer, events)
        indexer.stop()
        self.assertLess(time.monotonic() - start, 2.5)
        self.assertFalse(indexer.thread.is_alive())

    def test_configuration_only_accepts_explicit_absolute_roots_and_formats(self):
        with self.assertRaises(ValueError):
            validate_config(config("relative"))
        value = validate_config({**self.config, "formats": [".nda", ".xlsx", ".pdf"]})
        self.assertEqual(value["formats"], [".xlsx"])

    def test_corrupt_and_unknown_version_recover_derived_catalog_only(self):
        unrelated = Path(self.temporary.name) / "cellxplorer.db"
        unrelated.write_bytes(b"scientific database sentinel")
        self.catalog.path.write_bytes(b"broken search catalog")
        recovered = recover_catalog(self.catalog.path)
        self.assertEqual(recovered.roots(), [])
        with recovered.connect() as db:
            db.execute("PRAGMA user_version=999")
        self.assertEqual(recover_catalog(self.catalog.path).roots(), [])
        self.assertEqual(unrelated.read_bytes(), b"scientific database sentinel")

    def test_header_timeout_skips_one_file_and_reaches_later_files(self):
        indexer = SearchIndexer(self.catalog, monitoring=False, timeout=10, worker=blocked_header_worker)
        events = ScanEvents(self.catalog)
        clock = mock.Mock(wraps=time)
        receive = import_search_index.receive
        stalled = False

        def read(*args, **kwargs):
            nonlocal stalled
            try:
                message = receive(*args, **kwargs)
            except queue.Empty:
                if stalled:
                    clock.monotonic.return_value = kwargs["last_message"] + indexer.timeout + 1
                    stalled = False
                raise
            stalled = message["kind"] == "header"
            return message

        with patch.object(import_search_index, "time", clock), patch.object(import_search_index, "receive", read):
            try:
                indexer.start(self.config)
                indexer.refresh()
                state = events.terminal(35)
            finally:
                indexer.stop()
        self.assertEqual(state["status"], "needs_attention")
        self.assertEqual(self.catalog.search(self.config)["total"], 150)
        self.assertEqual(state["pending"], 0)
        self.assertFalse(indexer.thread.is_alive())

    def test_header_worker_crash_keeps_failed_file_retryable_and_continues(self):
        events = ScanEvents(self.catalog)
        indexer = SearchIndexer(self.catalog, monitoring=False, timeout=10, worker=crashed_header_worker)
        self.addCleanup(indexer.stop)
        indexer.start(self.config)
        indexer.refresh()
        state = events.terminal(20)
        indexer.stop()
        self.assertEqual(state["status"], "needs_attention")
        self.assertEqual(state["count"], 3)
        self.assertEqual(state["pending"], 0)
        with self.catalog.connect() as db:
            states = db.execute("SELECT metadata_state FROM entries ORDER BY canonical").fetchall()
        self.assertEqual([row[0] for row in states], ["unavailable", "ready", "ready"])

    def test_actual_spawn_scan_refresh_change_delete_offline_and_restart(self):
        source = Path(__file__).parent / "fixtures/golden_analysis/sources/cycles_time_steps.ndax"
        root = Path(self.temporary.name) / "sources"
        root.mkdir()
        target = root / "cell.ndax"
        shutil.copyfile(source, target)
        from openpyxl import Workbook
        Workbook().save(root / "unrelated.xlsx")
        settings = config(str(root))
        indexer = SearchIndexer(self.catalog, monitoring=False, timeout=45)
        events = ScanEvents(self.catalog)
        def wait_terminal():
            return events.terminal(60)
        try:
            indexer.start(settings)
            indexer.configure(settings)
            state = wait_terminal()
            self.assertEqual(state["status"], "ready")
            self.assertEqual(self.catalog.search(settings)["total"], 1)
            progress = indexer.root_snapshots()[0]
            self.assertEqual(progress["scan_phase"], "complete")
            self.assertEqual(progress["headers_completed"], progress["headers_total"])
            self.assertEqual(progress["headers_total"], 2)
            self.assertEqual(progress["excluded"], 1)
            old = self.catalog.search(settings)["items"][0]
            indexer.refresh()
            self.assertEqual(wait_terminal()["status"], "ready")
            self.assertEqual(self.catalog.search(settings)["items"][0]["metadata"], old["metadata"])
            self.assertEqual(indexer.root_snapshots()[0]["headers_total"], 0)
            target.rename(root / "renamed.ndax")
            indexer.refresh()
            self.assertEqual(wait_terminal()["status"], "ready")
            self.assertEqual(self.catalog.search(settings)["items"][0]["name"], "renamed.ndax")
            root.rename(root.with_name("offline"))
            indexer.refresh()
            self.assertEqual(wait_terminal()["status"], "offline")
            self.assertEqual(self.catalog.search(settings)["total"], 1)
            indexer.configure({**settings, "paused": True})
            self.assertEqual(self.catalog.roots()[0]["status"], "offline")
            root.with_name("offline").rename(root)
            indexer.stop()
            indexer.start(settings)
            indexer.refresh()
            self.assertEqual(wait_terminal()["status"], "ready")
        finally:
            indexer.stop()

    def test_stop_during_admission_prevents_starting_watchers(self):
        indexer = SearchIndexer(self.catalog)
        indexer.live = mock.Mock()
        indexer.admission = mock.Mock(side_effect=indexer.stop_event.set)
        with patch.object(indexer.stop_event, "wait", side_effect=[False, True]), \
                patch("backend.app.services.process_priority.apply_background_thread_priority"):
            indexer._monitor()
        indexer.admission.assert_called_once()
        indexer.live.tick.assert_not_called()

    def test_superseded_scan_and_delta_discard_inflight_batches(self):
        for delta in (False, True):
            with self.subTest(delta=delta):
                indexer = SearchIndexer(self.catalog)
                indexer.config = self.config
                indexer.live = mock.Mock()

                def supersede(*args, **kwargs):
                    indexer.epoch += 1
                    return dict(kind="batch", facts=[fact(r"C:\cycling\stale.ndax")])

                with patch.object(import_search_index.multiprocessing, "get_context") as context, \
                        patch.object(import_search_index, "receive", side_effect=supersede) as receive:
                    process = context.return_value.Process.return_value
                    process.is_alive.return_value = True
                    root = self.config["roots"][0]
                    if delta:
                        indexer._delta(root, self.config, indexer.epoch, [])
                    else:
                        indexer._scan(root, self.config, indexer.epoch)
                receive.assert_called_once()
                process.terminate.assert_called_once()
                process.join.assert_called_once_with(1)
                self.assertIsNone(indexer.process)
                indexer.live.require_recovery.assert_not_called()
                self.assertEqual(self.catalog.search(self.config)["total"], 0)

    def test_pause_after_spawn_requeues_root_without_reading(self):
        indexer = SearchIndexer(self.catalog, monitoring=False, pause_provider=lambda: True)
        indexer.config = self.config
        with patch.object(import_search_index.multiprocessing, "get_context") as context, \
                patch.object(import_search_index, "receive") as receive:
            process = context.return_value.Process.return_value
            process.is_alive.return_value = True
            indexer._scan(self.config["roots"][0], self.config, indexer.epoch)
        process.start.assert_called_once()
        process.terminate.assert_called_once()
        receive.assert_not_called()
        self.assertEqual(indexer.pending, ["root"])
        self.assertEqual(self.catalog.roots()[0]["status"], "paused")

    def test_worker_exit_after_empty_poll_drains_already_published_completion(self):
        """An exit notification must not overtake the final atomic spool frame."""
        self.check_worker_exit_completion(delta=False)

    def test_delta_worker_exit_after_empty_poll_drains_published_completion(self):
        self.check_worker_exit_completion(delta=True)

    def test_exited_worker_without_done_is_still_offline(self):
        self.check_worker_exit_completion(delta=False, completion=False)

    def test_exited_delta_worker_without_done_still_requires_recovery(self):
        self.check_worker_exit_completion(delta=True, completion=False)

    def test_locked_final_frame_after_worker_exit_retries_without_rescan(self):
        self.check_worker_exit_completion(delta=False, locked_final=True)

    def test_locked_final_delta_frame_after_exit_retries_without_recovery(self):
        self.check_worker_exit_completion(delta=True, locked_final=True)

    def check_worker_exit_completion(self, *, delta, completion=True, locked_final=False):
        indexer = SearchIndexer(self.catalog, monitoring=False)
        indexer.config = self.config
        if delta:
            indexer.live = mock.Mock(items={'root': {}})
        original_get = BatchSpool.get
        pending = {}

        def empty_then_publish(spool, timeout):
            if not pending:
                pending['spool'] = spool
                raise queue.Empty
            if locked_final and not pending.get("lock_seen"):
                pending["lock_seen"] = True
                raise PermissionError("final frame briefly locked")
            return original_get(spool, timeout)

        def observe_exit():
            if not pending.get('published'):
                pending['published'] = True
                spool = BatchSpool(str(pending['spool'].directory))
                spool.put(dict(kind='traversed', complete=True, discovered=0))
                if completion:
                    spool.put(dict(kind='done', warnings=0, recovery=False))
            return False

        process = mock.Mock()
        process.is_alive.side_effect = observe_exit
        with patch('backend.app.services.import_search_index.multiprocessing.get_context') as context, \
             patch.object(BatchSpool, 'get', empty_then_publish):
            context.return_value.Process.return_value = process
            if delta:
                indexer._delta(self.config['roots'][0], self.config, indexer.epoch, [])
            else:
                indexer._scan(self.config['roots'][0], self.config, indexer.epoch)
        if delta:
            if completion:
                indexer.live.require_recovery.assert_not_called()
            else:
                indexer.live.require_recovery.assert_called_once()
        else:
            self.assertEqual(self.catalog.roots()[0]['status'], 'ready' if completion else 'offline')
        process.terminate.assert_not_called()
        process.join.assert_called_once_with(1)


    def test_normalized_path_queries_and_canonical_relative_location(self):
        item = fact("Z:\\cycling\\sub\\a.ndax")
        item["canonical"] = path_key("\\\\server\\share\\cycling\\sub\\a.ndax")
        self.catalog.root_state("root", canonical_root=path_key("\\\\server\\share\\cycling"))
        self.catalog.apply_batch("root", "one", [item])
        for query in ("Z:/cycling/sub", "z:\\cycling\\sub", "\\\\server\\share\\cycling\\sub", "Z:/cycling/sub/../sub"):
            response = self.catalog.search(self.config, query=query)
            self.assertEqual(response["total"], 1, query)
            self.assertEqual(response["items"][0]["relative_path"], "sub\\a.ndax")

    def test_offline_or_remapped_alias_retains_searchable_location(self):
        settings = config("Z:\\cycling")
        self.catalog.sync_roots(settings["roots"])
        self.catalog.root_state("root", generation="one", canonical_root="z:\\cycling")
        item = fact("Z:\\cycling\\sub\\a.ndax")
        item["canonical"] = path_key("\\\\old-server\\share\\cycling\\sub\\a.ndax")
        self.catalog.apply_batch("root", "one", [item])
        result = self.catalog.search(settings)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["relative_path"], "sub\\a.ndax")


if __name__ == "__main__":
    unittest.main()
