"""Folders in an analysis's sample panel (Spec 133 Part E): storage, clean-up, portable, MCP."""

import json
import os
import sys
import unittest
from copy import deepcopy
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.db import Base
from app.models import Analysis, Cell, ReplicateGroup, ReplicateGroupCell
from app.routers.library import delete_cells_from_library
from app.services import analysis_cache, analysis_engine, analysis_usage, portable_analysis, sample_folders
from tests.db_template import copy_schema  # noqa: E402


def folders_value(**members):
    """Folders named by keyword with their member keys, then the top-level order."""
    folders = [
        {"id": name.lower(), "name": name, "collapsed": False, "members": list(keys)}
        for name, keys in members.items()
    ]
    return {"folders": folders, "order": [f"f:{folder['id']}" for folder in folders]}


class StorageTests(unittest.TestCase):
    def test_sample_keys_match_colour_slot_keys(self):
        self.assertEqual(sample_folders.sample_key({"kind": "cell", "ref_id": 7}), "c7")
        self.assertEqual(sample_folders.sample_key({"kind": "replicate_group", "ref_id": "3"}), "g3")
        self.assertIsNone(sample_folders.sample_key({"kind": "other", "ref_id": 3}))

    def test_strip_keeps_empty_folders(self):
        spec = {"sample_folders": folders_value(A=["c1", "g2"], B=["c3"])}
        spec["sample_folders"]["order"] += ["c4", "c1"]
        self.assertTrue(sample_folders.strip_keys(spec, ["c1", "c3"]))
        folders = spec["sample_folders"]["folders"]
        self.assertEqual([f["members"] for f in folders], [["g2"], []])
        self.assertEqual(spec["sample_folders"]["order"], ["f:a", "f:b", "c4"])
        self.assertFalse(sample_folders.strip_keys(spec, ["c99"]))
        self.assertFalse(sample_folders.strip_keys({}, ["c1"]))

    def test_remap_uses_the_import_id_map(self):
        value = folders_value(A=["c1", "c2", "g5", "c9"])
        value["order"] += ["c2", "c9"]
        mapped = sample_folders.remap(value, {1: 2, 2: 1}, {5: 37})
        self.assertEqual(mapped["folders"][0]["members"], ["c2", "c1", "g37"], "swapped ids stay apart")
        self.assertEqual(mapped["order"], ["f:a", "c1"], "samples not imported are dropped")
        self.assertEqual(value["folders"][0]["members"], ["c1", "c2", "g5", "c9"], "the source is not changed")
        self.assertIsNone(sample_folders.remap(None, {}, {}))

    def test_folder_names(self):
        spec = {"sample_folders": folders_value(NMC=["c1"], Blank=["c2"])}
        spec["sample_folders"]["folders"][1]["name"] = "  "
        self.assertEqual(sample_folders.folder_names_by_key(spec), {"c1": "NMC", "c2": "Folder"})

    def test_folders_are_outside_every_scientific_cache_identity(self):
        spec = analysis_engine.default_spec("A")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": 1}, {"kind": "cell", "ref_id": 2}]
        with_folders = deepcopy(spec)
        with_folders["sample_folders"] = folders_value(A=["c2"])
        with_folders["sample_folders"]["order"].append("c1")
        for kind in sorted(analysis_cache._SCIENTIFIC_RESULT_KINDS):
            self.assertEqual(
                analysis_cache._scientific_spec(spec, kind),
                analysis_cache._scientific_spec(with_folders, kind),
                kind,
            )


class CleanupTests(unittest.TestCase):
    def make_session(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        copy_schema(engine, Base.metadata)
        return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()

    def setUp(self):
        self.db = self.make_session()
        self.cells = [Cell(name=f"cell-{i}") for i in range(3)]
        self.db.add_all(self.cells)
        self.db.flush()
        self.group = ReplicateGroup(name="G")
        self.db.add(self.group)
        self.db.flush()
        self.db.add(ReplicateGroupCell(group_id=self.group.id, cell_id=self.cells[2].id))
        a, b, c = (cell.id for cell in self.cells)
        spec = analysis_engine.default_spec("A")
        spec["selection"]["entries"] = [
            {"kind": "cell", "ref_id": a},
            {"kind": "cell", "ref_id": b},
            {"kind": "replicate_group", "ref_id": self.group.id},
        ]
        spec["sample_folders"] = folders_value(F=[f"c{a}", f"g{self.group.id}"])
        spec["sample_folders"]["order"].append(f"c{b}")
        self.analysis = Analysis(title="A", spec=spec)
        plain = analysis_engine.default_spec("B")
        plain["selection"]["entries"] = [{"kind": "cell", "ref_id": a}]
        self.plain = Analysis(title="B", spec=plain)
        self.db.add_all([self.analysis, self.plain])
        self.db.commit()

    def test_deleting_cells_removes_their_keys_and_keeps_the_rest(self):
        a, b, _c = (cell.id for cell in self.cells)
        entries_before = deepcopy(self.analysis.spec["selection"]["entries"])
        plain_before = deepcopy(self.plain.spec)
        delete_cells_from_library(self.db, [a, b])
        self.db.commit()
        self.db.refresh(self.analysis)
        folders = self.analysis.spec["sample_folders"]
        self.assertEqual(folders["folders"][0]["members"], [f"g{self.group.id}"])
        self.assertEqual(folders["order"], ["f:f"])
        self.assertEqual(self.analysis.spec["selection"]["entries"], entries_before, "selection is not touched")
        self.db.refresh(self.plain)
        self.assertEqual(self.plain.spec, plain_before, "an analysis without folders is not rewritten")

    def test_deleting_the_last_member_cell_removes_the_emptied_group(self):
        result = delete_cells_from_library(self.db, [self.cells[2].id])
        self.db.commit()
        self.assertEqual(result["deleted_replicate_group_ids"], [self.group.id])
        self.db.refresh(self.analysis)
        self.assertEqual(self.analysis.spec["sample_folders"]["folders"][0]["members"], [f"c{self.cells[0].id}"])

    def test_stripping_a_replicate_group_leaves_an_empty_folder(self):
        spec = self.analysis.spec
        spec["sample_folders"]["folders"][0]["members"] = [f"g{self.group.id}"]
        self.analysis.spec = deepcopy(spec)
        self.db.commit()
        modified = analysis_usage.strip_replicate_groups_from_analyses(self.db, [self.group.id])
        self.db.commit()
        self.assertEqual(modified["modified_analysis_ids"], [self.analysis.id])
        self.db.refresh(self.analysis)
        self.assertEqual(self.analysis.spec["sample_folders"]["folders"][0]["members"], [])
        self.assertEqual(self.analysis.spec["sample_folders"]["folders"][0]["name"], "F")


class PortableTests(unittest.TestCase):
    def test_import_remaps_folder_keys_with_the_colour_slot_map(self):
        spec = analysis_engine.default_spec("A")
        spec["selection"]["entries"] = [{"kind": "cell", "ref_id": 1}, {"kind": "cell", "ref_id": 2},
                                        {"kind": "replicate_group", "ref_id": 5}]
        spec["color_slots"] = {"c1": 0, "c2": 1, "g5": 2}
        spec["sample_folders"] = folders_value(A=["c1", "g5"])
        spec["sample_folders"]["order"].append("c2")
        mapped = portable_analysis._remap_spec(spec, {1: 2, 2: 1}, {5: 37})
        self.assertEqual(mapped["color_slots"], {"c2": 0, "c1": 1, "g37": 2})
        self.assertEqual(mapped["sample_folders"]["folders"][0]["members"], ["c2", "g37"])
        self.assertEqual(mapped["sample_folders"]["order"], ["f:a", "c1"])
        self.assertNotIn("sample_folders", portable_analysis._remap_spec(analysis_engine.default_spec("B"), {}, {}))


class McpFolderTests(unittest.TestCase):
    """get_analysis reports folder names within the access scope (Spec 126.14)."""

    @classmethod
    def setUpClass(cls):
        from tests import test_mcp_access_scope as access

        cls.access = access

    def make(self, case):
        spec = deepcopy(case.in_f.spec)
        spec["selection"]["entries"] = [
            {"kind": "cell", "ref_id": case.c1},
            {"kind": "cell", "ref_id": case.c3},
            {"kind": "replicate_group", "ref_id": case.group.id},
        ]
        # c3 is in no shared folder or group, so a folder scope leaves it outside.
        spec["sample_folders"] = folders_value(**{"Batch cell-c1": [f"c{case.c1}", f"c{case.c3}"]})
        spec["sample_folders"]["order"].append(f"g{case.group.id}")
        case.in_f.spec = spec
        case.db.commit()

    def run_case(self, check, prepare=lambda case: None):
        access = self.access

        class Case(access.AccessBase):
            def runTest(inner):
                self.make(inner)
                prepare(inner)
                check(inner, access.structured(access.call(inner.db, "get_analysis", analysis_id=inner.in_f.id)))

        result = unittest.TestResult()
        # A bare TestCase.run skips the library and parser class fixtures.
        unittest.TestSuite([Case()]).run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(result.errors + result.failures, [], result.errors + result.failures)

    def test_folder_names_per_sample(self):
        def check(case, data):
            cell1, cell2, group = data["samples"]
            self.assertEqual(cell1["folder"], "Batch cell-c1")
            self.assertEqual(cell2["folder"], "Batch cell-c1")
            self.assertNotIn("folder", group, "a sample in no folder gets no key")

        self.run_case(check)

    def test_samples_outside_the_shared_folders_show_no_folder(self):
        def check(case, data):
            cell1, cell2, _group = data["samples"]
            self.assertEqual(cell1["folder"], "Batch cell-c1")
            self.assertTrue(cell2["outside_shared_folders"])
            self.assertNotIn("folder", cell2)

        self.run_case(check, prepare=lambda case: case.scope(case.folder.id))

    def test_hidden_names_reach_folder_names(self):
        def check(case, data):
            folder = data["samples"][0]["folder"]
            self.assertNotIn("cell-c1", json.dumps(data))
            self.assertEqual(folder, f"Batch Cell {case.c1}")

        self.run_case(check, prepare=lambda case: case.setting(hide_names=True))


if __name__ == "__main__":
    unittest.main()
