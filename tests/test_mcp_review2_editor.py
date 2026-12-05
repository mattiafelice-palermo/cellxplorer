"""Review 2 (R2-F7): recompute honours the analysis write guard."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import Analysis
from app.routers import analyses as analyses_router
from tests.test_mcp_library_changes import LibraryBase


class PastGuard(Exception):
    pass


class RecomputeGuardTests(LibraryBase):
    def make(self):
        task = self.start_for(self.group_sample())
        return self.save_task(task, "r2f7-0001")["analysis_id"]

    def compute(self, analysis_id, **fields):
        req = analyses_router.ComputeRequest(recompute=True, spec={"saved_plots": []}, **fields)
        return analyses_router.compute_analysis(analysis_id, req, self.db)

    def test_a_stale_recompute_is_refused_and_changes_nothing(self):
        analysis_id = self.make()
        before = self.db.get(Analysis, analysis_id).spec
        with self.assertRaises(HTTPException) as caught:
            self.compute(analysis_id, expected_modified_at="2000-01-01T00:00:00")
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail["code"], "analysis_changed")
        self.db.expire_all()
        self.assertEqual(self.db.get(Analysis, analysis_id).spec, before)

    def test_a_current_or_absent_precondition_goes_on_to_compute(self):
        analysis_id = self.make()
        current = self.db.get(Analysis, analysis_id).modified_at.isoformat()
        for value in (current, None):
            with mock.patch.object(analyses_router, "_guard_canonical_cycling", side_effect=PastGuard):
                with self.assertRaises(PastGuard):
                    self.compute(analysis_id, expected_modified_at=value)


if __name__ == "__main__":
    unittest.main()
