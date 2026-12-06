"""MCP source tools, regressions of independent review 6 (Spec 126.17).

The pre-commit check of an attach must not drop the attach's unflushed writes, ``add_index_folder`` saves
nothing for a cancelled or late call, and the app's own attach never sees the MCP callback.
"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import AppSetting, SourceFile
from app.routers import files as files_router
from app.services import import_search_index, mcp_calls, mcp_sources, mcp_tools
from tests import test_mcp_sources_e2e as e2e
from tests import test_mcp_sources_imports as base
from tests.test_mcp_sources_imports import error_text, structured


def same_path(path):
    """Compare folders by their final long form: a temp folder may be spelled with an
    8.3 short name (``RUNNER~1`` on CI) while the import records the resolved path."""
    return os.path.normcase(os.path.realpath(path))


class AttachWritesTests(e2e.EndToEndBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_calls.reset_for_tests)
        self.env.import_cells([{"name": "One", "files": [self.env.path("cell one.ndax")]}])
        self.one = self.env.cell_id("One")
        self.three = self.env.path("cell three.ndax")
        self.env.prepare("cell three.ndax")
        row = self.db.get(AppSetting, files_router.IMPORT_RECENT_FOLDERS_KEY)
        if row is None:  # an existing row, so the attach modifies a persistent object
            self.db.add(AppSetting(key=files_router.IMPORT_RECENT_FOLDERS_KEY, value=json.dumps([r"C:\nowhere"])))
        else:
            row.value = json.dumps([r"C:\nowhere"])
        self.db.commit()

    def recent(self):
        self.db.expire_all()
        return json.loads(self.db.get(AppSetting, files_router.IMPORT_RECENT_FOLDERS_KEY).value)

    def test_an_mcp_attach_still_records_the_recent_folder_and_the_size_backfill(self):
        structured(mcp_tools.call_tool(self.db, "attach_continuation", {"cell_id": self.one, "files": [self.three]}, call_id="r6-attach-1"))
        self.assertIn(same_path(os.path.dirname(self.three)), [same_path(p) for p in self.recent()])
        self.db.expire_all()
        attached = self.db.query(SourceFile).filter(SourceFile.filename == "cell three.ndax").one()
        self.assertIsNotNone(attached.observed_size)
        self.assertIsNotNone(attached.observed_mtime_ns)
        self.assertIsNone(files_router.ATTACH_BEFORE_COMMIT.get())  # reset after the call

    def test_the_apps_own_attach_runs_without_the_callback(self):
        self.assertIsNone(files_router.ATTACH_BEFORE_COMMIT.get())
        seen = []
        real = files_router._validate_registered_source_fingerprints

        def digest(db, ids):
            seen.append(files_router.ATTACH_BEFORE_COMMIT.get())
            return real(db, ids)

        _analysis, requests = mcp_sources.analyse_files_in_suggested_order(self.db, self.one, [self.three], "safe")
        with mock.patch.object(files_router, "_validate_registered_source_fingerprints", digest):
            files_router.attach_cell_continuations(self.one, files_router.AttachContinuationsRequest(sources=requests), self.db)
        self.assertEqual(seen, [None])
        self.db.expire_all()
        self.assertEqual(self.env.source_names("One"), ["cell one.ndax", "cell three.ndax"])
        self.assertIn(same_path(os.path.dirname(self.three)), [same_path(p) for p in self.recent()])


class AddFolderLateTests(base.IndexBase):
    def run_case(self, during):
        self.addCleanup(mcp_calls.reset_for_tests)
        folder = Path(self.index_dir.name) / "late-root"
        folder.mkdir()
        self.set_index([base.index_fact(r"C:\cycling\a.ndax")])
        before = len(import_search_index.load_config(self.db)["roots"])
        clock = {"now": 1000.0}
        mcp_calls.set_clock_for_tests(lambda: clock["now"])
        real, calls = Path.is_dir, {"n": 0}

        def is_dir(path):
            calls["n"] += 1
            if calls["n"] == 2:  # the handler's own check, after the gate
                during(clock)
            return real(path)

        with mock.patch.object(Path, "is_dir", is_dir):
            result = mcp_tools.call_tool(self.db, "add_index_folder", {"path": str(folder)}, call_id="r6-add-call")
        self.db.expire_all()
        return result, before

    def test_a_cancelled_call_saves_no_folder(self):
        result, before = self.run_case(lambda clock: mcp_calls.cancel("r6-add-call"))
        self.assertTrue(result["isError"])
        self.assertEqual(len(import_search_index.load_config(self.db)["roots"]), before)

    def test_a_late_call_saves_no_folder(self):
        result, before = self.run_case(lambda clock: clock.update(now=clock["now"] + 500.0))
        self.assertIn("time limit", error_text(result))
        self.assertEqual(len(import_search_index.load_config(self.db)["roots"]), before)


if __name__ == "__main__":
    unittest.main()
