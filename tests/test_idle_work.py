"""Spec 138.5 U4: background work stays quiet while nothing changes.

An idle search monitor and source monitor read and commit nothing once they
know the library state; a pause, a resume or a root change takes effect at
once. Background-job items are found by id, and the analyses that depend on a
Cell are found from their selections with one replicate-group query.
"""
from __future__ import annotations

import os
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from app.models import Analysis, Cell, ReplicateGroup, ReplicateGroupCell  # noqa: E402
from app.services import (  # noqa: E402
    automation,
    background_jobs,
    cache_maintenance,
    library_generation,
    source_monitor,
)
from app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from app.services.import_search_catalog import Catalog  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402


def counted_library():
    """An in-memory library whose session opens and commits are counted."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    copy_schema(engine, Base.metadata)
    library_generation.install(engine)
    counts = {"sessions": 0, "commits": 0}
    event.listen(engine, "commit", lambda _connection: counts.__setitem__("commits", counts["commits"] + 1))
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    class Counted:
        kw = factory.kw

        def __call__(self):
            counts["sessions"] += 1
            return factory()

    return Counted(), factory, counts


class SourceMonitorIdleTests(unittest.TestCase):
    def setUp(self):
        automation.reset_for_tests()
        source_monitor.reset_for_tests()
        self.addCleanup(automation.reset_for_tests)
        self.addCleanup(source_monitor.reset_for_tests)

    def run_scheduler(self, factory, passes: int) -> list[tuple[int, int]]:
        """Run the scheduler for ``passes`` waits; record the counts at each wait."""
        seen: list[tuple[int, int]] = []
        counts = factory.counts

        def fake_wait(_seconds):
            seen.append((counts["sessions"], counts["commits"]))
            if len(seen) >= passes:
                source_monitor._stop_event.set()
            return True

        originals = (source_monitor.SessionLocal, source_monitor._wake_event.wait)
        try:
            source_monitor._stop_event.clear()
            source_monitor.SessionLocal = factory
            source_monitor._wake_event.wait = fake_wait
            source_monitor._run_scheduler()
        finally:
            source_monitor.SessionLocal, source_monitor._wake_event.wait = originals
            source_monitor._stop_event.clear()
            source_monitor._wake_event.clear()
        return seen

    def library(self, *, paused: bool):
        counted, factory, counts = counted_library()
        counted.counts = counts
        with factory() as db:
            source_monitor.save_config(
                db, {**source_monitor.DEFAULT_CONFIG, "enabled": True, "interval_value": 6, "interval_unit": "hours"},
            )
            source_monitor._set(db, source_monitor.NEXT_RUN_KEY,
                                (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
            db.commit()
            if paused:
                automation.set_pause(db, 60)
        return counted, counts

    def test_an_idle_monitor_reads_once_and_commits_nothing(self):
        counted, counts = self.library(paused=False)
        start = (counts["sessions"], counts["commits"])
        seen = self.run_scheduler(counted, 20)  # ten idle minutes of 30 s waits
        self.assertEqual(seen[0], (start[0] + 2, start[1]))  # the inputs and the pause, read once
        self.assertEqual(seen[-1], seen[0])

    def test_a_paused_monitor_writes_its_status_once(self):
        counted, counts = self.library(paused=True)
        start_commits = counts["commits"]
        seen = self.run_scheduler(counted, 20)
        # Before: "paused" was committed on every pass. Now once, then nothing.
        self.assertEqual(seen[-1][1], start_commits + 1)
        self.assertEqual(seen[-1], seen[2])
        with counted() as db:
            self.assertEqual(source_monitor._get(db, source_monitor.LAST_STATUS_KEY), "paused")


class PauseCacheTests(unittest.TestCase):
    def setUp(self):
        automation.reset_for_tests()
        self.addCleanup(automation.reset_for_tests)

    def test_the_pause_is_read_once_and_a_change_wakes_listeners_at_once(self):
        counted, factory, counts = counted_library()
        woken = threading.Event()
        automation.add_pause_listener(woken.set)
        self.assertFalse(automation.is_paused_cached(counted))
        opened = counts["sessions"]
        for _ in range(20):
            self.assertFalse(automation.is_paused_cached(counted))
        self.assertEqual(counts["sessions"], opened)
        with factory() as db:
            automation.set_pause(db, 30)
        self.assertTrue(woken.is_set())
        self.assertTrue(automation.is_paused_cached(counted))
        woken.clear()
        with factory() as db:
            automation.set_pause(db, None)
        self.assertTrue(woken.is_set())
        self.assertFalse(automation.is_paused_cached(counted))


class CatalogRootsCacheTests(unittest.TestCase):
    def test_root_states_are_read_once_until_a_root_changes(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        catalog = Catalog(Path(folder.name) / "catalog.sqlite")
        catalog.sync_roots([{"id": "root", "path": "C:\\data", "enabled": True}])
        opened = []
        real_connect = catalog.connect

        def connect(*args, **kwargs):
            opened.append(True)
            return real_connect(*args, **kwargs)

        catalog.connect = connect
        first = catalog.roots(counts=False)
        first[0]["status"] = "changed by the caller"
        for _ in range(20):
            rows = catalog.roots(counts=False)
        self.assertEqual(len(opened), 1)
        self.assertNotEqual(rows[0]["status"], "changed by the caller")
        catalog.root_state("root", status="scanning")
        self.assertEqual(catalog.roots(counts=False)[0]["status"], "scanning")


class BackgroundJobIndexTests(unittest.TestCase):
    def setUp(self):
        background_jobs.clear_jobs()
        self.addCleanup(background_jobs.clear_jobs)

    def test_items_are_found_by_id_and_running_jobs_without_copies(self):
        items = [{"id": index, "label": f"{index}.ndax"} for index in range(500)]
        items.append({"id": 3, "label": "duplicate id"})
        job_id = background_jobs.create_job(kind="source_check", title="Check", description="", total=501, items=items)
        self.assertTrue(background_jobs.has_running_job())
        background_jobs.update_item(job_id, 3, status="running", detail="reading")
        background_jobs.record_result(job_id, 499, status="ready", detail="done")
        background_jobs.append_items(job_id, [{"id": "new", "label": "new.ndax"}])
        background_jobs.update_item(job_id, "new", status="running")
        job = background_jobs.get_job(job_id)
        by_label = {item["label"]: item for item in job["items"]}
        # The first item with an id is the one updated, as the linear scan did.
        self.assertEqual(by_label["3.ndax"]["detail"], "reading")
        self.assertEqual(by_label["duplicate id"]["status"], "queued")
        self.assertEqual(by_label["499.ndax"]["status"], "ready")
        self.assertEqual(by_label["new.ndax"]["status"], "running")
        background_jobs.update_job(job_id, status="completed")
        self.assertFalse(background_jobs.has_running_job())

    def test_a_cancelled_job_finds_the_items_that_replaced_its_own(self):
        job_id = background_jobs.create_job(kind="source_check", title="Check", description="", total=1,
                                            items=[{"id": 1, "label": "old"}])
        background_jobs.update_job(job_id, status="cancelled")
        background_jobs.update_job(job_id, status="running", items=[{"id": "2", "label": "new"}])
        background_jobs.update_item(job_id, 2, detail="stopped")
        job = background_jobs.get_job(job_id)
        self.assertEqual((job["status"], job["items"][0]["detail"]), ("cancelled", "stopped"))


def selection(kind: str, ref_id: int) -> dict:
    return {"selection": {"entries": [{"kind": kind, "ref_id": ref_id}]}}


class DependentAnalysisTests(unittest.TestCase):
    def test_dependents_come_from_selections_and_one_group_query(self):
        _counted, factory, _counts = counted_library()
        with factory() as db:
            cells = [Cell(name=f"cell {index}") for index in range(3)]
            db.add_all(cells)
            db.flush()
            group = ReplicateGroup(name="group")
            db.add(group)
            db.flush()
            db.add(ReplicateGroupCell(group_id=group.id, cell_id=cells[1].id))
            direct = Analysis(title="direct", spec=selection("cell", cells[0].id))
            grouped = Analysis(title="grouped", spec={"saved_plots": [{"selection": selection("replicate_group", group.id)["selection"]}]})
            unrelated = Analysis(title="unrelated", spec=selection("cell", cells[2].id))
            db.add_all([direct, grouped, unrelated])
            db.commit()
            statements: list[str] = []
            listener = lambda *args: statements.append(args[2])  # noqa: E731
            event.listen(db.get_bind(), "before_cursor_execute", listener)
            try:
                found = cache_maintenance.dependent_analysis_ids(db, [cells[0].id, cells[1].id])
            finally:
                event.remove(db.get_bind(), "before_cursor_execute", listener)
            self.assertEqual(found, sorted([direct.id, grouped.id]))
            self.assertEqual(len(statements), 2)
            # An analysis changed in this session but not flushed is seen as changed.
            unrelated.spec = selection("cell", cells[0].id)
            self.assertIn(unrelated.id, cache_maintenance.dependent_analysis_ids(db, [cells[0].id]))


if __name__ == "__main__":
    unittest.main()
