"""Spec 138.2 S6: continued-Cell folder watching lists each folder once, filters
by name first, and joins the resolved folder with each plain name instead of
resolving every file, with the same paths ``resolve()`` gives."""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))

from app.db import Base  # noqa: E402
from app.models import Cell, CellFolderWatch, CellFolderWatchCandidate, SourceFile, Test, TestFile  # noqa: E402
from app.services import cell_folder_watch, network_paths  # noqa: E402
from app.services.filesystem_cleanup import TemporaryDirectory  # noqa: E402
from tests.db_template import copy_schema  # noqa: E402

NOW = datetime(2026, 8, 20, tzinfo=timezone.utc)


class FolderListingTests(unittest.TestCase):
    def folder(self) -> Path:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    def test_joined_paths_equal_resolve_for_every_listed_file(self):
        folder = self.folder()
        names = ["part-01.ndax", "Part-02.NDAX", "MiXeD Case run.xlsx", "ünïcode é.txt", "no_extension", "a.b.c.mpr"]
        for name in names:
            (folder / name).write_bytes(b"x")
        (folder / "sub").mkdir()
        # The folder typed in another case still gives the on-disk spelling.
        typed = str(folder).swapcase() if os.name == "nt" else str(folder)
        listing = cell_folder_watch._list_folder(typed)
        self.assertTrue(listing.is_dir and listing.complete)
        self.assertEqual(sorted(path.name for path in listing.files), sorted(names))
        self.assertEqual(set(listing.resolved), set(listing.files))
        for path in listing.files:
            self.assertEqual(listing.resolved[path], str(path.resolve()), path.name)

    def test_links_and_rewritten_names_are_resolved_on_their_own(self):
        folder = self.folder()
        (folder / "target.ndax").write_bytes(b"x")
        try:
            os.symlink(folder / "target.ndax", folder / "link.ndax")
        except (OSError, NotImplementedError):
            linked = False
        else:
            linked = True
        listing = cell_folder_watch._list_folder(str(folder))
        if linked:
            link = next(path for path in listing.files if path.name == "link.ndax")
            self.assertNotIn(link, listing.resolved)
            self.assertEqual(cell_folder_watch._resolved(link, listing), str(link.resolve()))
        with patch.object(cell_folder_watch.os, "scandir", side_effect=OSError("gone")):
            self.assertFalse(cell_folder_watch._list_folder(str(folder)).complete)
        self.assertFalse(cell_folder_watch._list_folder(str(folder / "missing")).is_dir)

    def test_network_folders_are_listed_on_several_threads(self):
        folders = [self.folder() for _ in range(3)]
        threads = set()
        real = cell_folder_watch._list_folder

        def listed(path):
            import threading
            threads.add(threading.current_thread().name)
            return real(path)

        with patch.object(network_paths, "is_network_path", return_value=True), \
                patch.object(cell_folder_watch, "_list_folder", side_effect=listed):
            listings = cell_folder_watch._list_folders([str(folder) for folder in folders] + [str(folders[0])])
        self.assertEqual(set(listings), {str(folder) for folder in folders})
        self.assertTrue(all(name.startswith("folder-watch-list") for name in threads))


class FolderPassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 200 unrelated files, made once: creating them is most of the cost.
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.unrelated = Path(directory.name)
        for index in range(200):
            open(cls.unrelated / f"other-{index:03d}.csv", "wb").close()

    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        copy_schema(engine, Base.metadata)
        self.db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
        self.addCleanup(self.db.close)
        self.folder = self.unrelated
        self.addCleanup(lambda: [path.unlink() for path in self.folder.iterdir() if path.suffix == ".ndax"])

    def add_watch(self, name: str):
        source_path = self.folder / f"{name}-01.ndax"
        source_path.write_bytes(b"existing")
        source = SourceFile(hash=name * 64, path=str(source_path), filename=source_path.name, size=8, ext="ndax",
                            location_status="online", parse_status="parsed")
        cell = Cell(name=f"Cell {name}")
        test = Test(cell=cell, name="Imported file")
        watch = CellFolderWatch(cell=cell, folder_path=str(self.folder), enabled=True, pattern_kind="glob",
                                pattern=f"{name}-*.ndax", extensions=["ndax"], source_formats=[],
                                ordering_rule="timestamp_filename_hash")
        self.db.add_all([cell, source, test, TestFile(test=test, file=source, position=0), watch])
        self.db.commit()
        return watch

    def test_unrelated_files_are_never_resolved_and_the_folder_is_listed_once(self):
        first, second = self.add_watch("a"), self.add_watch("b")
        (self.folder / "a-02.ndax").write_bytes(b"new")
        resolved_files = []
        real_resolve = Path.resolve

        def counted(path, *args, **kwargs):
            if path.suffix:
                resolved_files.append(path.name)
            return real_resolve(path, *args, **kwargs)

        real_scandir = os.scandir
        listings = []

        def scandir(path):
            listings.append(str(path))
            return real_scandir(path)

        with patch.object(Path, "resolve", counted), patch.object(cell_folder_watch.os, "scandir", scandir):
            results = cell_folder_watch.run_folder_watch_pass(
                self.db, monitor_enabled=True, automation_paused=False, stability_seconds=3600, retry_count=3, now=NOW)
        # Only the Cells' own sources are resolved, as before; no listed file is.
        self.assertEqual(sorted(resolved_files), ["a-01.ndax", "b-01.ndax"])
        self.assertEqual(len(listings), 1)
        self.assertEqual([result["watch_id"] for result in results], [first.id, second.id])
        rows = {row.filename: row for row in self.db.query(CellFolderWatchCandidate)}
        self.assertEqual(set(rows), {"a-02.ndax"})
        self.assertEqual(rows["a-02.ndax"].path, str((self.folder / "a-02.ndax").resolve()))
        self.assertEqual(rows["a-02.ndax"].status, "pending_stability")


if __name__ == "__main__":
    unittest.main()
