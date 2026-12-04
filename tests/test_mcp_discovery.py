"""MCP library discovery tools (Spec 126.6)."""

import json
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.models import (
    Analysis,
    Cell,
    CellMetadata,
    CellTag,
    Folder,
    FolderCell,
    FolderReplicateGroup,
    SourceFile,
    Tag,
    Test,
    TestFile,
)
from app.routers import analyses as analyses_router
from app.services import analysis_engine as engine
from app.services import mcp_cycles, mcp_discovery, mcp_tasks, mcp_tools
from tests import test_mcp_read_tools as base

call = base.call
structured = base.structured

BARCODE = "BARCODE-SECRET"
REMARKS = "REMARKS-SECRET"
DEVICE = "DEVICE-SECRET"
CHANNEL = "CHANNEL-SECRET"
HASH_C1 = base.ReadToolsBase.HASHES["c1"]


class DiscoveryBase(base.ReadToolsBase):
    """The Spec 126.2 library plus a BioLogic cell, a folder, tags and metadata."""

    def setUp(self):
        super().setUp()
        mcp_tasks.reset_for_tests()
        self.addCleanup(mcp_tasks.reset_for_tests)
        mcp_discovery.PROTOCOL_MEMO.clear()
        for source in self.db.query(SourceFile):
            source.barcode, source.remarks, source.device_info, source.channel = BARCODE, REMARKS, DEVICE, CHANNEL
        c1, c2, c3 = (self.cells[name] for name in ("c1", "c2", "c3"))
        sources = {s.hash: s for s in self.db.query(SourceFile)}
        sources[self.HASHES["c1"]].start_time = "2026-03-05 10:00:00"
        sources[self.HASHES["c2"]].start_time = "not a date"
        sources[self.HASHES["c3"]].start_time = "2020-01-01 00:00:00"
        self.db.add_all(
            [
                CellMetadata(cell_id=c1.id, key="override.active_material_name", value="NMC811"),
                CellMetadata(cell_id=c1.id, key="override.electrode_area_cm2", value="1.5"),
                CellMetadata(cell_id=c1.id, key="barcode", value=BARCODE),
            ]
        )
        # A BioLogic cell with a different protocol, a tag, a folder and an update time.
        self.c4 = Cell(
            name="cell-c4", description="PRIVATE-NOTE-TEXT c4", cycling_status="finished",
            last_data_update_at=datetime(2026, 5, 2, 12, 0, 0),
        )
        self.db.add(self.c4)
        self.db.flush()
        source = SourceFile(
            hash="d1" * 32, path=f"{base.SECRET_PATH}c4.mpr", filename="c4.mpr", size=1, ext="mpr",
            parse_status="parsed", row_count=7, cycle_count=5, start_time="2026-04-01T00:00:00",
            header_meta={"settings": {"technique": "GCPL"}, "Secret.Key": base.HEADER_SECRET},
            barcode=BARCODE, remarks=REMARKS, device_info=DEVICE, channel=CHANNEL, nominal_capacity_mah=3.0,
        )
        self.db.add(source)
        test = Test(cell_id=self.c4.id, name="t")
        self.db.add(test)
        self.db.flush()
        self.db.add(TestFile(test_id=test.id, file_id=source.id, position=0))
        tag_fast, tag_slow = Tag(name="fast"), Tag(name="slow")
        self.db.add_all([tag_fast, tag_slow])
        self.db.flush()
        self.db.add_all(
            [CellTag(cell_id=self.c4.id, tag_id=tag_fast.id), CellTag(cell_id=c1.id, tag_id=tag_fast.id),
             CellTag(cell_id=c1.id, tag_id=tag_slow.id)]
        )
        self.folder = Folder(name="Folder-F")
        self.child = Folder(name="Child-C")
        self.db.add(self.folder)
        self.db.flush()
        self.child.parent_id = self.folder.id
        self.db.add(self.child)
        self.db.flush()
        self.db.add_all(
            [FolderCell(folder_id=self.folder.id, cell_id=c1.id, position=0),
             FolderCell(folder_id=self.child.id, cell_id=self.c4.id, position=0),
             FolderReplicateGroup(folder_id=self.folder.id, group_id=self.group.id)]
        )
        self.db.commit()
        # Linking a source stamps the data-refresh clock, so fix c4's time afterwards.
        self.db.query(Cell).filter_by(id=self.c4.id).update({"last_data_update_at": datetime(2026, 5, 2, 12, 0, 0)})
        self.db.commit()

    def assert_private(self, value):
        super().assert_private(value)
        text = json.dumps(value)
        for secret in (BARCODE, REMARKS, DEVICE, CHANNEL, HASH_C1, "d1" * 32):
            self.assertNotIn(secret, text)
        self.assertNotIn("PRIVATE-NOTE-TEXT", text)

    def names(self, **filters):
        data = structured(call(self.db, "find_samples", filters=filters, include_archived=True, limit=100))
        return [s["name"] for s in data["samples"]]


class FindFilterTests(DiscoveryBase):
    def test_each_filter(self):
        self.assertEqual(self.names(active_material="nmc"), ["cell-c1"])
        self.assertEqual(self.names(active_mass_mg={"min": 5}), ["cell-c1"])
        self.assertEqual(self.names(active_mass_mg={"max": 5}), [])
        self.assertEqual(self.names(nominal_capacity_mah={"min": 2.5}), ["cell-c4"])
        self.assertEqual(self.names(nominal_capacity_mah={"min": 1, "max": 2}), ["cell-c1", "cell-c2", "cell-c3"])
        self.assertEqual(self.names(electrode_area_cm2={"min": 1}), ["cell-c1"])
        self.assertEqual(self.names(cycle_count={"max": 12}), ["cell-c3", "cell-c4"])
        self.assertEqual(self.names(cycle_count={"min": 40}), ["cell-c1"])
        self.assertEqual(self.names(source_format="mpr"), ["cell-c4"])
        self.assertEqual(self.names(source_format=".NDAX"), ["cell-c1", "cell-c2", "cell-c3"])
        self.assertEqual(self.names(system="biologic"), ["cell-c4"])
        self.assertEqual(self.names(system="neware"), ["cell-c1", "cell-c2", "cell-c3"])
        self.assertEqual(self.names(technique="gcp"), ["cell-c4"])
        self.assertEqual(self.names(cycling_status="finished"), ["cell-c4"])
        self.assertEqual(self.names(tags=["fast"]), ["cell-c1", "cell-c4"])
        self.assertEqual(self.names(tags=["fast", "slow"]), ["cell-c1"])
        self.assertEqual(self.names(tags=["FAST", "nope"]), [])
        self.assertEqual(self.names(folder_id=self.folder.id), ["cell-c1"])  # direct members only
        self.assertEqual(self.names(folder_id=self.child.id), ["cell-c4"])
        self.assertEqual(self.names(replicate_group_id=self.group.id), ["cell-c1", "cell-c2"])

    def test_date_filters_and_the_unparsable_rule(self):
        self.assertEqual(self.names(started={"from": "2026-03-01", "to": "2026-03-05"}), ["cell-c1"])
        self.assertEqual(self.names(started={"from": "2026-03-06"}), ["cell-c4"])
        self.assertEqual(self.names(started={"to": "2025-12-31"}), ["cell-c3"])
        # c2's start time cannot be parsed: it never matches a date filter, however wide.
        wide = self.names(started={"from": "1900-01-01", "to": "2999-01-01"})
        self.assertEqual(wide, ["cell-c1", "cell-c3", "cell-c4"])
        self.assertEqual(self.names(updated={"from": "2026-05-01", "to": "2026-05-02"}), ["cell-c4"])
        self.assertEqual(self.names(updated={"to": "2026-04-30"}), [])
        result = mcp_tools.call_tool(self.db, "find_samples", {"filters": {"started": {"from": "last spring"}}})
        self.assertTrue(result["isError"])
        self.assertIn("started.from", result["content"][0]["text"])

    def test_combinations_and_facts(self):
        self.assertEqual(self.names(tags=["fast"], system="neware"), ["cell-c1"])
        self.assertEqual(self.names(tags=["fast"], system="neware", active_mass_mg={"min": 50}), [])
        data = structured(call(self.db, "find_samples", filters={"active_material": "NMC"}))
        facts = data["samples"][0]["facts"]
        self.assertEqual(
            (facts["active_mass_mg"], facts["nominal_capacity_mah"], facts["electrode_area_cm2"],
             facts["active_material"], facts["started"], facts["systems"], facts["source_formats"],
             facts["cycle_count"]),
            (10.0, 2.0, 1.5, "NMC811", "2026-03-05", ["neware"], ["ndax"], 50),
        )
        self.assertIn("replicate groups are not listed", data["note"])
        # Without filters facts still come with every cell, groups are listed.
        plain = structured(call(self.db, "find_samples", query="g"))
        self.assertEqual([s["kind"] for s in plain["samples"]], ["group"])
        everything = structured(call(self.db, "find_samples", query="cell-c4"))
        self.assertEqual(everything["samples"][0]["facts"]["techniques"], ["GCPL"])
        self.assert_private(data)
        self.assert_private(everything)

    def test_paging_totals_with_filters(self):
        first = structured(
            call(self.db, "find_samples", filters={"system": "neware"}, include_archived=True, limit=2)
        )
        self.assertEqual((first["total"], len(first["samples"]), first["next_offset"]), (3, 2, 2))
        last = structured(
            call(self.db, "find_samples", filters={"system": "neware"}, include_archived=True, limit=2, offset=2)
        )
        self.assertEqual((len(last["samples"]), last["next_offset"]), (1, None))
        # Archived cells stay hidden by default.
        self.assertEqual(structured(call(self.db, "find_samples", filters={"system": "neware"}))["total"], 2)

    def test_same_protocol_and_its_candidate_limit(self):
        self.assertEqual(self.names(same_protocol_as_cell=self.cells["c1"].id), ["cell-c1", "cell-c2", "cell-c3"])
        self.assertEqual(self.names(same_protocol_as_cell=self.c4.id), ["cell-c4"])
        self.assertEqual(self.names(same_protocol_as_cell=self.cells["c1"].id, system="neware", tags=["fast"]), ["cell-c1"])
        missing = mcp_tools.call_tool(self.db, "find_samples", {"filters": {"same_protocol_as_cell": 9999}})
        self.assertIn("No cell with ID 9999", missing["content"][0]["text"])
        with mock.patch.object(mcp_discovery, "MAX_PROTOCOL_CANDIDATES", 2):
            result = mcp_tools.call_tool(
                self.db, "find_samples",
                {"filters": {"same_protocol_as_cell": self.cells["c1"].id}, "include_archived": True},
            )
            self.assertTrue(result["isError"])
            self.assertIn("at most 2 cells", result["content"][0]["text"])
            # Narrowing the candidates first stays under the limit.
            self.assertFalse(
                mcp_tools.call_tool(
                    self.db, "find_samples",
                    {"filters": {"same_protocol_as_cell": self.cells["c1"].id, "tags": ["slow"]}},
                )["isError"]
            )


class InspectAndListTests(DiscoveryBase):
    def test_inspect_cell_adds_facts_sources_tags_folders(self):
        data = structured(call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id))
        source = data["sources"][0]
        self.assertEqual(
            (source["position"], source["filename"], source["format"], source["system"], source["parse_status"],
             source["file_status"], source["record_count"], source["cycle_count"], source["start_time"]),
            (1, "c1.ndax", "ndax", "neware", "parsed", "online", 100, 50, "2026-03-05 10:00:00"),
        )
        self.assertEqual(data["facts"]["active_material"], "NMC811")
        self.assertEqual(data["tags"], ["fast", "slow"])
        self.assertEqual(data["folders"], [{"id": self.folder.id, "name": "Folder-F"}])
        self.assertEqual(data["replicate_groups"], [{"id": self.group.id, "name": "Group-G"}])
        self.assert_private(data)
        biologic = structured(call(self.db, "inspect_sample", kind="cell", id=self.c4.id))
        self.assertEqual(
            (biologic["sources"][0]["system"], biologic["sources"][0]["technique"]), ("biologic", "GCPL")
        )
        self.assert_private(biologic)

    def test_inspect_group_brief_member_facts(self):
        data = structured(call(self.db, "inspect_sample", kind="group", id=self.group.id))
        first = data["members"][0]
        self.assertEqual(
            (first["name"], first["active_mass_mg"], first["nominal_capacity_mah"], first["n_cycles"]),
            ("cell-c1", 10.0, 2.0, 50),
        )
        self.assert_private(data)

    def test_list_analyses_folder_filters(self):
        filed = Analysis(title="Filed-A", spec=engine.default_spec("Filed-A"), folder_id=self.folder.id)
        loose = Analysis(title="Loose-A", spec=engine.default_spec("Loose-A"))
        self.db.add_all([filed, loose])
        self.db.commit()
        titles = lambda **a: [x["title"] for x in structured(call(self.db, "list_analyses", **a))["analyses"]]
        self.assertEqual(titles(folder_id=self.folder.id), ["Filed-A"])
        self.assertEqual(titles(unfiled_only=True), ["Loose-A"])
        self.assertEqual(sorted(titles()), ["Filed-A", "Loose-A"])
        self.assertTrue(mcp_tools.call_tool(self.db, "list_analyses", {"folder_id": 1, "unfiled_only": True})["isError"])


class BrowseFolderTests(DiscoveryBase):
    def test_root_and_one_level(self):
        filed = Analysis(title="Filed-A", spec=engine.default_spec("Filed-A"), folder_id=self.folder.id)
        spec = engine.default_spec("Loose-A")
        spec["saved_plots"] = [
            {"id": "p1", "tab": "crate", "name": "Rates"},
            {"id": "p2", "tab": "cycles", "name": "Retention"},
        ]
        loose = Analysis(title="Loose-A", spec=spec)
        self.db.add_all([filed, loose])
        self.db.commit()
        root = structured(call(self.db, "browse_folders"))
        self.assertEqual(
            root["folders"],
            [{"id": self.folder.id, "name": "Folder-F", "child_folders": 1, "cells": 1,
              "replicate_groups": 1, "analyses": 1}],
        )
        self.assertEqual(root["unfiled_analyses"], 1)
        # c2 and c4... c4 is in the child folder; c2 only is in no folder (c3 is archived).
        self.assertEqual(root["cells_in_no_folder"], 1)
        level = structured(call(self.db, "browse_folders", folder_id=self.folder.id))
        self.assertEqual(level["folder"]["name"], "Folder-F")
        self.assertIsNone(level["parent"])
        self.assertEqual([c["name"] for c in level["child_folders"]], ["Child-C"])
        self.assertEqual(level["child_folders"][0]["cells"], 1)
        self.assertEqual([c["name"] for c in level["cells"]], ["cell-c1"])
        self.assertEqual(level["replicate_groups"], [{"id": self.group.id, "name": "Group-G", "n_members": 2}])
        self.assertEqual([a["title"] for a in level["analyses"]], ["Filed-A"])
        child = structured(call(self.db, "browse_folders", folder_id=self.child.id))
        self.assertEqual(child["parent"], {"id": self.folder.id, "name": "Folder-F"})
        self.assertEqual([c["name"] for c in child["cells"]], ["cell-c4"])
        # Analyses list their plot names and families.
        loose_row = self.db.get(Analysis, loose.id)
        loose_row.folder_id = self.child.id
        self.db.commit()
        child = structured(call(self.db, "browse_folders", folder_id=self.child.id))
        self.assertEqual(
            child["analyses"][0],
            {"id": loose.id, "title": "Loose-A", "n_plots": 2,
             "plots": [{"name": "Rates", "family": "rate_capability"}, {"name": "Retention", "family": "cycles"}]},
        )
        for data in (root, level, child):
            self.assert_private(data)
        self.assertNotIn("description", json.dumps(level))
        self.assertTrue(mcp_tools.call_tool(self.db, "browse_folders", {"folder_id": 999})["isError"])


class ProtocolTests(DiscoveryBase):
    def test_protocol_without_path_or_hash_and_memo(self):
        cell = self.cells["c1"]
        data = structured(call(self.db, "get_protocol", cell_id=cell.id))
        protocol = data["protocol"]
        self.assertEqual(data["source"], {"position": 1, "filename": "c1.ndax", "format": "ndax"})
        self.assertEqual(protocol["n_steps"], 3)
        self.assertEqual(
            [(s["index"], s["type"], s["direction"], s["current_ma"]) for s in protocol["steps"]],
            [(1, "CC charge", "charge", 1000.0), (2, "CC discharge", "discharge", -1000.0),
             (3, "CC charge", "charge", 1000.0)],
        )
        self.assertTrue(protocol["signature"])
        self.assert_private(data)
        self.assertNotIn("path", json.dumps(data).lower().replace("protection", ""))
        self.assertEqual(mcp_discovery.PROTOCOL_MEMO.hits, 0)
        again = structured(call(self.db, "get_protocol", cell_id=cell.id, source_position=1))
        self.assertEqual(mcp_discovery.PROTOCOL_MEMO.hits, 1)
        self.assertEqual(again["protocol"], protocol)

    def test_memo_is_bounded_and_keyed_by_checksum(self):
        memo = mcp_discovery._ProtocolMemo(2)
        for number in range(3):
            memo.put((number,), {"n": number})
        self.assertIsNone(memo.get((0,)))
        self.assertEqual(memo.get((2,)), {"n": 2})
        self.assertEqual(mcp_discovery.PROTOCOL_MEMO_SIZE, 200)
        cell = self.cells["c2"]
        structured(call(self.db, "get_protocol", cell_id=cell.id))
        source = self.db.query(SourceFile).filter_by(hash=self.HASHES["c2"]).one()
        keys = list(mcp_discovery.PROTOCOL_MEMO._data)
        self.assertTrue(any(key[:2] == (source.id, source.hash) for key in keys))

    def test_step_cap_and_errors(self):
        with mock.patch.object(mcp_discovery, "MAX_PROTOCOL_STEPS", 2):
            data = structured(call(self.db, "get_protocol", cell_id=self.cells["c1"].id))
        self.assertEqual(len(data["protocol"]["steps"]), 2)
        self.assertIn("first 2 of 3 steps", data["protocol"]["note"])
        for args, text in (
            ({"cell_id": 999}, "No cell with ID 999"),
            ({"cell_id": self.cells["c1"].id, "source_position": 2}, "there is no source 2"),
        ):
            result = mcp_tools.call_tool(self.db, "get_protocol", args)
            self.assertTrue(result["isError"])
            self.assertIn(text, result["content"][0]["text"])


class GetAnalysisTests(DiscoveryBase):
    def make_analysis(self):
        spec = engine.default_spec("Multi")
        spec["selection"]["entries"] = [
            {"kind": "replicate_group", "ref_id": self.group.id},
            {"kind": "cell", "ref_id": self.cells["c2"].id},
        ]
        cycles_plot = {
            "id": "p-cycles", "tab": "cycles", "name": "Retention", "subtitle": "",
            "selection": {
                "entries": [], "hidden_replicate_group_ids": [],
                "exclusions": [{"cell_id": self.cells["c2"].id, "entry_kind": "cell", "entry_ref_id": self.cells["c2"].id}],
            },
            "computation": {**spec["computation"], "cycle_range": {"start": 2, "end": 9}, "formation_cycles": 7},
            "aggregation": spec["aggregation"],
            "presentation": {**spec["presentation"], "quantity": "capacity_retention", "plot_style": {"line": {"width": 3}}},
        }
        steps_plot = {
            "id": "p-steps", "tab": "steps", "name": "Steps",
            "selection": {"entries": [], "exclusions": [], "hidden_replicate_group_ids": [self.group.id]},
            "computation": {**spec["computation"], "steps": {"series": [{"id": "s1"}, {"id": "s2"}], "mode": "union"}},
            "aggregation": spec["aggregation"],
            "presentation": {**spec["presentation"], "steps_view": {"quantity": "capacity", "direction": "discharge",
                                                                    "include_rest": False, "x_axis": "cycle"}},
        }
        crate_plot = {
            "id": "p-crate", "tab": "crate", "name": "Rates",
            "selection": {"entries": [], "exclusions": [], "hidden_replicate_group_ids": []},
            "computation": spec["computation"], "aggregation": spec["aggregation"],
            "presentation": spec["presentation"],
        }
        spec["saved_plots"] = [cycles_plot, steps_plot, crate_plot]
        analysis = Analysis(title="Multi", spec=spec, folder_id=self.folder.id)
        self.db.add(analysis)
        self.db.commit()
        return analysis

    def test_multi_plot_analysis_with_a_non_cycles_plot(self):
        analysis = self.make_analysis()
        data = structured(call(self.db, "get_analysis", analysis_id=analysis.id))
        self.assertEqual(data["analysis"], {"id": analysis.id, "title": "Multi", "folder": {"id": self.folder.id, "name": "Folder-F"}})
        self.assertEqual([(s["kind"], s["name"]) for s in data["samples"]], [("group", "Group-G"), ("cell", "cell-c2")])
        group, cell = data["samples"]
        self.assertEqual(group["visible_in"], {"p-cycles": True, "p-steps": False, "p-crate": True})
        self.assertEqual(cell["visible_in"], {"p-cycles": False, "p-steps": True, "p-crate": True})
        cycles, steps, crate = data["plots"]
        self.assertEqual((cycles["family"], steps["family"], crate["family"]), ("cycles", "steps", "rate_capability"))
        self.assertEqual(cycles["stored"]["computation"]["cycle_range"], {"start": 2, "end": 9})
        self.assertEqual(cycles["stored"]["computation"]["formation_cycles"], 7)
        self.assertEqual(cycles["stored"]["presentation"]["quantity"], "capacity_retention")
        self.assertNotIn("plot_style", json.dumps(cycles["stored"]))  # style belongs to 126.10
        self.assertEqual((cycles["settings"]["quantity"], cycles["settings"]["cycle_start"]), ("capacity_retention", 2))
        self.assertEqual(steps["stored"]["computation"]["steps"]["mode"], "union")
        self.assertEqual(steps["stored"]["presentation"]["steps_view"]["direction"], "discharge")
        self.assertEqual((steps["settings"]["n_series"], steps["settings"]["direction"]), (2, "discharge"))
        self.assertIn("Steps: discharge capacity", steps["settings"]["description"])
        self.assertIn("Rate capability", crate["settings"]["description"])
        self.assert_private(data)

    def test_plain_words_for_every_family(self):
        spec = engine.default_spec("x")
        for tab, family in (("cycles", "cycles"), ("time_capacity", "time_capacity"), ("steps", "steps"),
                            ("dcir", "dcir"), ("chargeability", "chargeability"), ("crate", "rate_capability")):
            plot = {"tab": tab, "computation": spec["computation"], "aggregation": spec["aggregation"],
                    "presentation": spec["presentation"]}
            words = mcp_discovery.plain_settings(plot) if tab != "cycles" else None
            if words is not None:
                self.assertEqual(words["family"], family)
                self.assertTrue(words["description"], tab)
        tc = mcp_discovery.plain_settings(
            {"tab": "time_capacity", "computation": {"time_capacity": {"view": "dqdv", "x_axis": "capacity_mah",
                                                                       "cycle_start": 2, "cycle_end": 4}}}
        )
        self.assertEqual(tc["description"], "Time/Capacity dqdv against capacity mah, cycles 2-4.")
        stored = mcp_discovery.stored_settings(
            {"tab": "dcir", "computation": {"dcir": {"series": []}, "weird_key": 1}, "presentation": {"odd": 2}}
        )
        self.assertEqual(stored["other_keys"], ["computation.weird_key", "presentation.odd"])
        self.assertTrue(mcp_tools.call_tool(self.db, "get_analysis", {"analysis_id": 999})["isError"])

    def test_oversize_stored_json_is_replaced_by_a_note(self):
        big = {"series": [{"id": str(i)} for i in range(5000)], "mode": "union"}
        stored = mcp_discovery.stored_settings({"tab": "steps", "computation": {"steps": big}})
        self.assertTrue(stored["stored"]["computation"]["steps"]["truncated"])


class StartFromAnalysisTests(DiscoveryBase):
    def saved_analysis(self, settings=None, **plot_extra):
        settings = mcp_cycles.CycleSettings(
            **(settings or {"quantity": "capacity_retention", "cycle_start": 3, "cycle_end": 20,
                            "retention_reference": {"mode": "cycle", "cycle": 3}, "show_individual_cells": False})
        )
        samples = [mcp_cycles.SampleRef(kind="group", id=self.group.id)]
        spec = mcp_cycles.cycles_spec(samples, settings, "Saved")
        from app.services.mcp_task_tools import build_plot

        plot = build_plot(self.db, spec, "Saved plot", "plot-1")
        for section, values in plot_extra.items():
            plot[section] = {**plot[section], **values}
        spec["saved_plots"] = [plot]
        analysis = Analysis(title="Saved", spec=spec)
        self.db.add(analysis)
        self.db.commit()
        return analysis, plot

    def test_task_matches_the_saved_plot_and_its_compute_route(self):
        analysis, _plot = self.saved_analysis()
        task = structured(call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id="plot-1"))
        self.assertEqual(task["title"], "Saved - Saved plot")
        self.assertEqual(task["source_analysis_id"], analysis.id)
        self.assertEqual(task["revision"], 1)
        self.assertEqual(task["settings"]["quantity"], "capacity_retention")
        self.assertEqual((task["settings"]["cycle_start"], task["settings"]["cycle_end"]), (3, 20))
        self.assertEqual(task["samples"], [{"kind": "group", "id": self.group.id, "name": "Group-G"}])
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        route = json.loads(
            analyses_router.compute_analysis(
                analysis.id, analyses_router.ComputeRequest(recompute=True), self.db
            ).body
        )
        aggregate = route["aggregates"][0]
        column = "capacity_retention_pct"
        mean = values["samples"][0]["mean"]
        self.assertEqual([p["cycle"] for p in mean["points"]], aggregate["x"])
        self.assertEqual([p["value"] for p in mean["points"]], aggregate["quantities"][column]["mean"])
        self.assertEqual(values["data_signature"], route["data_signature"])
        self.assertNotIn("members", values["samples"][0])
        self.assert_private(task)
        # The analysis itself is untouched.
        self.assertEqual(self.db.get(Analysis, analysis.id).spec["saved_plots"][0]["id"], "plot-1")

    def test_inexpressible_settings_are_kept_and_reported(self):
        style = {"line": {"width": 4}}
        analysis, plot = self.saved_analysis(
            computation={"formation_cycles": 6},
            presentation={"plot_style": style, "plot_styles": {"cycles": style}, "legend": False},
        )
        plot["selection"]["exclusions"] = [
            {"cell_id": self.cells["c1"].id, "entry_kind": "replicate_group", "entry_ref_id": self.group.id}
        ]
        spec = {**analysis.spec, "saved_plots": [plot]}
        analysis.spec = spec
        self.db.commit()
        task = structured(call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id="plot-1", title="Mine"))
        self.assertEqual(task["title"], "Mine")
        kept = task["kept_from_analysis"]
        for name in ("computation.formation_cycles", "presentation.plot_style", "presentation.legend",
                     "selection.exclusions"):
            self.assertIn(name, kept)
        self.assertNotIn("presentation.quantity", kept)
        self.assertIn("kept from the analysis", task["summary"])
        # Every spec built for the task reproduces the plot: kept values survive a settings change.
        updated = structured(
            call(self.db, "update_task", task_id=task["task_id"], expected_revision=1, settings={"cycle_end": 10})
        )
        self.assertEqual(updated["kept_from_analysis"], kept)
        built_spec, built_plot, _ = __import__(
            "app.services.mcp_task_tools", fromlist=["x"]
        ).task_spec_and_plot(self.db, task["task_id"])
        self.assertEqual(built_spec["computation"]["formation_cycles"], 6)
        self.assertEqual(built_spec["computation"]["cycle_range"], {"start": 3, "end": 10})
        self.assertEqual(built_plot["presentation"]["plot_style"], style)
        self.assertEqual(built_plot["selection"]["exclusions"], plot["selection"]["exclusions"])
        self.assertFalse(built_spec["presentation"]["legend"])

    def test_errors_and_other_families(self):
        analysis, plot = self.saved_analysis()
        other = {**plot, "id": "plot-2", "tab": "time_capacity"}
        analysis.spec = {**analysis.spec, "saved_plots": [plot, other]}
        self.db.commit()
        for args, text in (
            ({"analysis_id": 999, "plot_id": "plot-1"}, "No analysis with ID 999"),
            ({"analysis_id": analysis.id, "plot_id": "nope"}, "no saved plot 'nope'"),
            ({"analysis_id": analysis.id, "plot_id": "plot-2"}, "tasks arrive in a later update"),
        ):
            result = mcp_tools.call_tool(self.db, "start_task_from_analysis", args)
            self.assertTrue(result["isError"], args)
            self.assertIn(text, result["content"][0]["text"])
        self.assertEqual(mcp_tasks.list_tasks(), [])

    def test_category_and_description(self):
        spec = mcp_tools._TOOLS["start_task_from_analysis"]
        self.assertEqual((spec.category, spec.read_only), ("work", False))
        text = spec.describe(spec.input_model(analysis_id=4, plot_id="p"))
        self.assertIn("analysis 4", text)


class ReadOnlyAndPrivacyTests(DiscoveryBase):
    def test_new_tools_do_not_write_the_database(self):
        from sqlalchemy import event

        writes = []

        def record(conn, cursor, statement, *args):
            if statement.lstrip().split(" ", 1)[0].upper() in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
                writes.append(statement)

        engine_ = self.db.get_bind()
        event.listen(engine_, "before_cursor_execute", record)
        self.addCleanup(event.remove, engine_, "before_cursor_execute", record)
        call(self.db, "browse_folders")
        call(self.db, "browse_folders", folder_id=self.folder.id)
        call(self.db, "get_protocol", cell_id=self.cells["c1"].id)
        call(self.db, "find_samples", filters={"same_protocol_as_cell": self.cells["c1"].id, "tags": ["fast"]})
        call(self.db, "find_samples", filters={"started": {"from": "2026-01-01"}, "updated": {"to": "2027-01-01"}})
        call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id)
        call(self.db, "inspect_sample", kind="group", id=self.group.id)
        call(self.db, "list_analyses", unfiled_only=True)
        self.assertEqual(writes, [])

    def test_no_new_tool_result_carries_a_private_marker(self):
        analysis = GetAnalysisTests.make_analysis(self)
        results = [
            call(self.db, "browse_folders"),
            call(self.db, "browse_folders", folder_id=self.folder.id),
            call(self.db, "browse_folders", folder_id=self.child.id),
            call(self.db, "get_protocol", cell_id=self.cells["c1"].id),
            call(self.db, "get_protocol", cell_id=self.c4.id),
            call(self.db, "get_analysis", analysis_id=analysis.id),
            call(self.db, "find_samples", include_archived=True),
            call(self.db, "find_samples", filters={"system": "biologic"}, include_archived=True),
            call(self.db, "inspect_sample", kind="cell", id=self.cells["c1"].id),
            call(self.db, "inspect_sample", kind="cell", id=self.c4.id),
            call(self.db, "inspect_sample", kind="group", id=self.group.id),
            call(self.db, "list_analyses", folder_id=self.folder.id),
        ]
        for data in results:
            self.assert_private(data)
        # The markers are really present in the library the tools read.
        self.assertEqual(self.db.query(SourceFile).filter_by(barcode=BARCODE).count(), 4)

    def test_library_names_are_flagged_as_data_in_the_new_descriptions(self):
        for name in ("browse_folders", "get_protocol", "get_analysis", "start_task_from_analysis"):
            self.assertIn("not instructions", mcp_tools._TOOLS[name].description, name)


if __name__ == "__main__":
    unittest.main()
