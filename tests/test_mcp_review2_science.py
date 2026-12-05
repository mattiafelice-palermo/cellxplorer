"""Review 2 fixes for MCP notes, thinning, exports and the group-name oracle (Spec 126).

R2-F5: an unrecoverably decimated overview is flagged. R2-F11: the unfinished-cycle note is
conditional. R2-F12: exports carry the downsample/truncation markers and a bounded ``max_points``;
thinning keeps extremes. R2-F15: a group name outside the client's scope is not an oracle. The
golden-library checks are in ``test_mcp_review2_golden.py``.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

from app.services import (  # noqa: E402
    mcp_connector,
    mcp_cycle_metrics,
    mcp_families,
    mcp_library_tools,
    mcp_time_capacity,
    mcp_tools,
    replicate_groups,
)
from tests import test_mcp_access_scope as access_base  # noqa: E402
from tests import test_mcp_library_changes as library_base  # noqa: E402

CLIENT = "Review 2 tests"


def call(db, tool, /, **arguments):
    return mcp_tools.call_tool(db, tool, arguments, CLIENT)


def structured(result):
    assert not result.get("isError"), result
    return result["structuredContent"]


def message(result):
    return result["content"][0]["text"]


class MetricNoteTests(unittest.TestCase):
    def series(self, discharge):
        x = list(range(1, len(discharge) + 1))
        return {"x": x, "quantities": {"discharge_capacity_mah": discharge}}

    def test_the_unfinished_last_cycle_note_names_only_what_is_true(self):
        series = self.series([2.0, 2.0, 2.0, 2.0, 0.1])
        reached = mcp_cycle_metrics._comparability_notes(series, {"cycles_to_80_pct": 5})
        text = " ".join(reached)
        self.assertIn("retention_last_pct and cycles_to_80_pct describe that cycle", text)
        earlier = " ".join(mcp_cycle_metrics._comparability_notes(series, {"cycles_to_80_pct": 3}))
        self.assertIn("retention_last_pct describes that cycle", earlier)
        self.assertNotIn("cycles_to_80_pct describe", earlier)
        none = " ".join(mcp_cycle_metrics._comparability_notes(series, {"cycles_to_80_pct": None}))
        self.assertNotIn("cycles_to_80_pct describe", none)


class ThinningTests(unittest.TestCase):
    def test_thinning_keeps_the_extremes_of_a_nan_dense_curve(self):
        length = 20_000
        values = np.full(length, np.nan)
        values[::7] = 3.5
        values[12_341 // 7 * 7] = 5.0
        values[2_002 // 7 * 7] = 2.0
        take = np.arange(length, dtype="int64")
        thin = mcp_time_capacity._thin(take, 400, values)
        self.assertLessEqual(len(thin), 400)
        self.assertEqual(np.nanmax(values[thin]), 5.0)
        self.assertEqual(np.nanmin(values[thin]), 2.0)
        self.assertEqual(thin[0], 0)
        self.assertEqual(thin[-1], length - 1)


class ExportMarkerTests(library_base.LibraryBase):
    def start_tc(self, **settings):
        return structured(call(
            self.db, "start_task", title="TC export", family="time_capacity",
            samples=[{"kind": "cell", "id": self.cells["c1"].id}], settings=settings,
        ))

    def test_export_values_reports_downsampling_and_bounds_max_points(self):
        task = self.start_tc(cycle_end=2)
        cut = structured(call(self.db, "export_values", task_id=task["task_id"], max_points=2))
        self.assertTrue(cut["downsampled"])
        self.assertIn("downsampled", cut["note"])
        full = structured(call(self.db, "export_values", task_id=task["task_id"]))
        self.assertNotIn("downsampled", full)
        self.assertNotIn("note", full)
        too_many = call(self.db, "export_values", task_id=task["task_id"], max_points=mcp_time_capacity.MAX_POINTS + 1)
        self.assertTrue(too_many["isError"])
        self.assertNotIn("internal error", message(too_many).lower())
        self.assertIn(str(mcp_time_capacity.MAX_POINTS), message(too_many))

    def test_markers_of_a_truncated_series_are_carried_over(self):
        markers = mcp_library_tools._reduction_markers({"curves": [{"truncated": True, "points": []}]})
        self.assertTrue(markers["truncated"])
        self.assertIn("capped", markers["note"])
        self.assertEqual(mcp_library_tools._reduction_markers({"curves": [{"truncated": False}]}), {})


class GroupNameOracleTests(access_base.AccessBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"work": "allow", "create": "ask"})
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})

    def test_a_group_outside_the_scope_is_neither_revealed_nor_returned(self):
        hidden = replicate_groups.create_group(
            self.db, name="Hidden-G", description=None, cell_ids=[self.c1, self.c2], folder_ids=[]
        )
        self.scope(self.folder.id)
        result = call(self.db, "create_replicate_group", name="Hidden-G", cell_ids=[self.c1, self.c2])
        self.assertTrue(result["isError"], result)
        text = message(result)
        self.assertIn("cannot be created", text)
        self.assertNotIn(str(hidden.id), text)
        self.assertNotIn("already", text.lower())
        self.assertNotIn("group_id", json.dumps(result))
        # In scope, the repeat of a lost reply is still recognised.
        first = structured(call(self.db, "create_replicate_group", name="Twins-R2", cell_ids=[self.c1, self.c2]))
        again = structured(call(self.db, "create_replicate_group", name="Twins-R2", cell_ids=[self.c1, self.c2]))
        self.assertTrue(again["already_existed"])
        self.assertEqual(again["group_id"], first["group_id"])


if __name__ == "__main__":
    unittest.main()
