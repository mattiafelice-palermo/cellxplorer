"""Spec 126.17 Amendment 1: a merge keeps notes instead of refusing, and an AI import fills notes like the app.

Notes equal to the Remarks of one of the merged-in cell's files stay with that file; notes the
scientist wrote are appended to the kept cell's notes under a header. The assistant is told which
case applies, never the text. ``import_cells`` starts each new cell's notes from the Remarks of its
first file, as the app's import dialog does, without returning the Remarks.
"""

import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import ActivityEvent, Cell, CellMetadata, SourceFile
from app.services import cell_merge, mcp_access, mcp_connector
from tests import test_mcp_sources_e2e as e2e
from tests import test_mcp_sources_imports as base
from tests.test_mcp_sources_imports import REMARK, call, error_text, structured

SCIENTIST_NOTE = "Refilled electrolyte zebra-7 before the restart"


def dump(value) -> str:
    return json.dumps(value, default=str)


class MergeNotesTests(base.ContinuationBase):
    def header(self) -> str:
        return f"Notes from cell 'B-cell-Continue' (merged {date.today().isoformat()}):"

    def test_notes_that_are_the_files_remarks_do_not_block_and_stay_with_the_file(self):
        self.b.description = REMARK
        self.db.commit()
        checked = cell_merge.preview(self.db, self.a.id, self.b.id)
        self.assertTrue(checked["can_merge"], checked["reasons"])
        self.assertEqual(checked["notes"]["kind"], "remarks")
        result = cell_merge.merge(self.db, self.a.id, self.b.id)
        self.assertEqual(result["notes"]["kind"], "remarks")
        self.db.expire_all()
        self.assertIsNone(self.db.get(Cell, self.a.id).description)
        self.assertIsNone(self.db.get(Cell, self.b.id))
        moved = self.db.query(SourceFile).filter(SourceFile.hash == base.HASH_B).one()
        self.assertEqual(moved.remarks, REMARK)  # the text stays with the file

    def test_notes_of_the_scientist_are_appended_under_a_header(self):
        self.b.description = f"  {SCIENTIST_NOTE}\n"
        self.db.commit()
        checked = cell_merge.preview(self.db, self.a.id, self.b.id)
        self.assertTrue(checked["can_merge"], checked["reasons"])
        self.assertEqual(checked["notes"]["kind"], "appended")
        self.assertEqual(checked["notes"]["preview"], SCIENTIST_NOTE)
        cell_merge.merge(self.db, self.a.id, self.b.id)
        self.db.expire_all()
        self.assertEqual(self.db.get(Cell, self.a.id).description, f"{self.header()}\n{SCIENTIST_NOTE}")

    def test_appended_after_the_kept_cells_own_notes(self):
        self.a.description = "Cell A notes\n"
        self.b.description = SCIENTIST_NOTE
        self.db.commit()
        cell_merge.merge(self.db, self.a.id, self.b.id)
        self.db.expire_all()
        self.assertEqual(self.db.get(Cell, self.a.id).description, f"Cell A notes\n\n{self.header()}\n{SCIENTIST_NOTE}")

    def test_the_card_preview_is_cut_at_200_characters(self):
        self.b.description = "x" * 250
        self.db.commit()
        self.assertEqual(cell_merge.preview(self.db, self.a.id, self.b.id)["notes"]["preview"], "x" * 200 + "…")

    def test_other_uses_still_block(self):
        self.b.description = SCIENTIST_NOTE
        self.db.add(CellMetadata(cell_id=self.b.id, key="lab_book", value="mine"))
        self.db.commit()
        checked = cell_merge.preview(self.db, self.a.id, self.b.id)
        self.assertFalse(checked["can_merge"])
        self.assertNotIn("notes", " ".join(checked["reasons"]))

    def test_the_assistant_learns_the_case_never_the_text(self):
        mcp_access.update_settings(self.db, share={"notes": True})  # even with notes shared
        self.addCleanup(lambda: mcp_access.update_settings(self.db, share={"notes": False}))
        self.b.description = SCIENTIST_NOTE
        self.db.commit()
        check = structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertTrue(check["can_merge"])
        self.assertIn("added to the end of the kept cell's notes", check["notes_note"])
        self.assertNotIn("zebra-7", dump(check))
        result = structured(self.merge())
        self.assertIn("added to the end", result["notes_note"])
        self.assertNotIn("zebra-7", dump(result))
        events = self.db.query(ActivityEvent).filter_by(action="cell_merged").all()
        self.assertEqual(len(events), 1)
        self.assertNotIn("zebra-7", dump({"message": events[0].message, "details": events[0].details}))
        self.assertEqual(events[0].details["notes"], "appended")

    def test_the_remarks_case_is_told_without_the_text(self):
        self.b.description = REMARK
        self.db.commit()
        check = structured(call(self.db, "check_continuation", cell_id=self.a.id, from_cell_id=self.b.id))
        self.assertIn("file's Remarks", check["notes_note"])
        self.assertNotIn(REMARK, dump(check))

    def test_the_approval_card_shows_the_start_of_the_notes_to_the_scientist_only(self):
        self.b.description = SCIENTIST_NOTE
        self.db.commit()
        mcp_connector.set_connector(self.db, policies={"change": "ask"})
        result, asked = base.ask(self.db, "merge_continuation_cell", cell_id=self.a.id, from_cell_id=self.b.id)
        base.unanswered(result)
        self.assertNotIn("zebra-7", dump(result))
        # The client's question says what happens to the notes, never their text.
        self.assertNotIn("zebra-7", dump(asked.asked))
        self.assertIn("Notes: its own notes are added to the end of the kept cell's notes", asked.asked[0]["consequences"])
        details = "\n".join(asked.approvals[0].details)  # kept on the server only
        self.assertIn(f"Notes added to the kept cell's notes: {SCIENTIST_NOTE}", details)


class ImportNotesTests(e2e.EndToEndBase):
    def test_import_cells_starts_the_notes_from_the_first_files_remarks(self):
        env = self.env
        remarks = {"cell one.ndax": "First file remarks zebra-8", "cell two.ndax": "Second file remarks"}
        real_inspect = e2e.files_router.inspect_import_paths

        def inspect(request, db):
            result = real_inspect(request, db)
            for preview in result["files"]:
                preview["remarks"] = remarks.get(Path(preview["source_path"]).name, preview.get("remarks"))
            return result

        with mock.patch.object(e2e.files_router, "inspect_import_paths", side_effect=inspect):
            env.prepare("cell one.ndax", "cell two.ndax")
            result = call(self.db, "import_cells", cells=[
                {"name": "Chained notes", "files": [env.path("cell one.ndax"), env.path("cell two.ndax")]},
                {"name": "Single notes", "files": [env.path("cell three.ndax")]},
            ])
            self.assertNotIn("zebra-8", dump(result))
            env.wait(result)
        self.db.expire_all()
        self.assertEqual(self.db.query(Cell).filter_by(name="Chained notes").one().description, "First file remarks zebra-8")
        single = self.db.query(Cell).filter_by(name="Single notes").one()
        source = single.tests[0].file_links[0].file
        self.assertEqual(single.description, (source.remarks or "").strip() or None)


if __name__ == "__main__":
    unittest.main()
