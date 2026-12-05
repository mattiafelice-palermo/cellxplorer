"""MCP family tasks: Steps, DCIR, chargeability and rate capability (Spec 126.8)."""

import copy
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("CELLXPLORER_DATA", str(ROOT / ".test-cellxplorer"))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from tests.mcp_client_answer import client_call
from app.db import get_db
from app.models import Analysis, Cell, SourceFile, Test, TestFile
from app.routers import analyses as analyses_router
from app.routers import mcp as mcp_router
from app.services import (
    analysis_engine as engine,
    cache,
    family_compute,
    mcp_connector,
    mcp_cycles,
    mcp_families,
    mcp_render_queue,
    mcp_task_tools,
    mcp_tasks,
    mcp_tools,
    parsing,
    protocol,
)
from app.services.filesystem_cleanup import remove_tree
from tests import test_mcp_tasks as tasks_base
from tests.test_analysis_engine import (
    analysis_protocol_header,
    dcir_protocol_header,
    synth_dcir_raw,
)
from tests.test_mcp_connector import asgi_request

structured = tasks_base.structured
raw_request = tasks_base.raw_request


def call(db, tool, **arguments):
    """Like the other MCP tests' helper, but a tool argument may itself be called ``name``."""
    return mcp_tools.call_tool(db, tool, arguments)


class FamilyBase(tasks_base.TasksBase):
    def setUp(self):
        super().setUp()
        self.addCleanup(mcp_connector.set_connector, self.db, policies={"work": "allow", "create": "ask"})
        mcp_connector.set_connector(self.db, policies={"work": "allow", "create": "allow"})

    def cell_ids(self, *names):
        return [{"kind": "cell", "id": self.cells[name].id} for name in names]

    def protocol_of(self, name="c1"):
        return structured(call(self.db, "get_protocol", cell_id=self.cells[name].id))["protocol"]

    def steps_settings(self, **extra):
        signature = self.protocol_of()["signature"]
        return {
            "segments": [
                {"name": "Discharge", "targets": [{"protocol_signature": signature, "step_indices": [2]}]}
            ],
            **extra,
        }

    def start_steps(self, **extra):
        return structured(
            call(
                self.db, "start_task", title="Steps task", samples=self.cell_ids("c1"),
                family="steps", settings=self.steps_settings(**extra),
            )
        )

    def use_dcir_fixture(self):
        """Give c1 the DCIR protocol and recording of the engine tests; restore afterwards."""
        hash_ = self.HASHES["c1"]
        source = self.cells["c1"].tests[0].file_links[0].file
        original_frame, original_header = self.FRAMES[hash_], source.header_meta

        def restore():
            self.FRAMES[hash_] = original_frame
            source.header_meta = original_header
            self.db.flush()
            remove_tree(cache.raw_path(hash_).parent, ignore_errors=True)
            cache.build(hash_, f"{hash_}.ndax")
            mcp_discovery_memo_clear()

        self.addCleanup(restore)
        self.FRAMES[hash_] = synth_dcir_raw()
        source.header_meta = dcir_protocol_header()
        self.db.flush()
        remove_tree(cache.raw_path(hash_).parent, ignore_errors=True)
        cache.build(hash_, f"{hash_}.ndax")
        mcp_discovery_memo_clear()

    def dcir_target(self):
        found = structured(call(self.db, "find_dcir_pulses", samples=self.cell_ids("c1")))
        return found, {c["target"]["rest_step_index"]: c["target"] for c in found["candidates"]}


def mcp_discovery_memo_clear():
    from app.services import mcp_discovery

    mcp_discovery.PROTOCOL_MEMO.clear()


class TaskPlotTests(FamilyBase):
    def test_start_with_a_family_and_the_default_is_still_cycles(self):
        task = self.start()
        self.assertEqual([(p["plot_key"], p["family"]) for p in task["plots"]], [("p1", "cycles")])
        self.assertEqual(task["settings"]["cycle_end"], 10)
        steps = self.start_steps()
        self.assertEqual([(p["plot_key"], p["family"]) for p in steps["plots"]], [("p1", "steps")])
        self.assertIsNone(steps["settings"])
        self.assertEqual(steps["plots"][0]["settings"]["segments"][0]["name"], "Discharge")
        self.assertEqual(steps["plots"][0]["name"], "Steps task")

    def test_add_and_remove_plots_bump_the_revision(self):
        task = self.start()
        added = structured(
            call(
                self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1,
                family="steps", name="Discharge steps", settings=self.steps_settings(),
            )
        )
        self.assertEqual((added["revision"], [p["plot_key"] for p in added["plots"]]), (2, ["p1", "p2"]))
        self.assertEqual(added["plots"][1]["name"], "Discharge steps")
        self.assertIn("Added Steps plot 'Discharge steps' (p2)", added["actions"][-1]["text"])
        stale = call(
            self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="chargeability"
        )
        self.assertTrue(stale["isError"])
        self.assertEqual(stale["structuredContent"]["revision"], 2)
        removed = structured(
            call(self.db, "remove_task_plot", task_id=task["task_id"], expected_revision=2, plot_key="p2")
        )
        self.assertEqual((removed["revision"], len(removed["plots"])), (3, 1))
        last = call(self.db, "remove_task_plot", task_id=task["task_id"], expected_revision=3, plot_key="p1")
        self.assertIn("at least one plot", last["content"][0]["text"])
        # Plot keys are never reused.
        again = structured(
            call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=3, family="chargeability")
        )
        self.assertEqual([p["plot_key"] for p in again["plots"]], ["p1", "p3"])

    def test_at_most_eight_plots_and_unique_names(self):
        task = self.start()
        revision = 1
        for number in range(7):
            snapshot = structured(
                call(
                    self.db, "add_task_plot", task_id=task["task_id"], expected_revision=revision,
                    family="chargeability", name=f"Charge {number}",
                )
            )
            revision = snapshot["revision"]
        self.assertEqual(len(snapshot["plots"]), 8)
        refused = call(
            self.db, "add_task_plot", task_id=task["task_id"], expected_revision=revision, family="chargeability"
        )
        self.assertIn("at most 8 plots", refused["content"][0]["text"])
        removed = structured(
            call(self.db, "remove_task_plot", task_id=task["task_id"], expected_revision=revision, plot_key="p2")
        )
        duplicate = call(
            self.db, "add_task_plot", task_id=task["task_id"], expected_revision=removed["revision"],
            family="chargeability", name="charge 3",
        )
        self.assertIn("already has a plot named", duplicate["content"][0]["text"])

    def test_a_plot_key_is_required_with_several_plots_and_the_log_names_the_plot(self):
        task = self.start()
        two = structured(
            call(
                self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="chargeability",
                name="Fast charge", settings={"final_soc_min_pct": 90},
            )
        )
        self.assertEqual(two["plots"][1]["settings"]["final_soc_min_pct"], 90)
        missing = call(self.db, "update_task", task_id=task["task_id"], expected_revision=2, settings={"cycle_end": 4})
        self.assertIn("name one with plot_key", missing["content"][0]["text"])
        wrong = call(
            self.db, "update_task", task_id=task["task_id"], expected_revision=2, plot_key="p9",
            settings={"cycle_end": 4},
        )
        self.assertIn("no plot 'p9'", wrong["content"][0]["text"])
        # The Cycles plot keeps its own settings; the patch is checked against its family.
        updated = structured(
            call(
                self.db, "update_task", task_id=task["task_id"], expected_revision=2, plot_key="p2",
                settings={"x_axis": "capacity_mah", "time_unit": "h"},
            )
        )
        self.assertEqual(updated["plots"][1]["settings"]["x_axis"], "capacity_mah")
        self.assertEqual(updated["settings"]["cycle_end"], 10)
        self.assertEqual(updated["actions"][-1]["text"], "Fast charge: Set x axis to capacity_mah; Set time unit to h")
        bad = call(
            self.db, "update_task", task_id=task["task_id"], expected_revision=3, plot_key="p2",
            settings={"cycle_end": 4},
        )
        self.assertTrue(bad["isError"])
        self.assertIn("cycle_end", bad["content"][0]["text"])
        cycles = structured(
            call(
                self.db, "update_task", task_id=task["task_id"], expected_revision=3, plot_key="p1",
                settings={"cycle_end": 4},
            )
        )
        self.assertTrue(cycles["actions"][-1]["text"].startswith(f"{task['plots'][0]['name']}: Set cycles"))

    def test_nested_settings_merge_and_the_single_plot_contract_is_unchanged(self):
        task = structured(
            call(
                self.db, "start_task", title="Rate", samples=self.cell_ids("c1"), family="rate_capability",
                settings={"charge": {"selected_rates_c": [0.5, 1.0]}},
            )
        )
        updated = structured(
            call(
                self.db, "update_task", task_id=task["task_id"], expected_revision=1,
                settings={"charge": {"enabled": False}},
            )
        )
        charge = updated["plots"][0]["settings"]["charge"]
        self.assertEqual((charge["enabled"], charge["selected_rates_c"]), (False, [0.5, 1.0]))
        # A single-plot task's actions carry no plot prefix.
        self.assertEqual(updated["actions"][-1]["text"], "Changed the charge")

    def test_settings_are_validated_per_family_with_named_errors(self):
        for family, settings, text in (
            ("steps", {}, "needs at least one segment"),
            ("dcir", {}, "needs at least one segment"),
            ("chargeability", {"x_axis": "voltage"}, "x_axis"),
            ("chargeability", {"initial_soc_max_pct": 90, "final_soc_min_pct": 10}, "window would be empty"),
            ("rate_capability", {"charge": {"enabled": False}, "discharge": {"enabled": False}}, "Enable at least one"),
            ("rate_capability", {"x_axis": "current_ma_g"}, "Active mass is missing for cell 'cell-c2'"),
            ("chargeability", {"y_axis": "current_ma_cm2"}, "Electrode area is missing"),
        ):
            result = call(
                self.db, "start_task", title="x", samples=self.cell_ids("c1", "c2"), family=family, settings=settings
            )
            self.assertTrue(result["isError"], (family, settings))
            self.assertIn(text, result["content"][0]["text"], (family, settings))
        self.assertEqual(mcp_tasks.list_tasks(), [])
        unknown = call(self.db, "start_task", title="x", samples=self.cell_ids("c1"), family="polarization")
        self.assertTrue(unknown["isError"])


class SegmentValidationTests(FamilyBase):
    def test_unknown_signatures_indices_and_series_are_named(self):
        signature = self.protocol_of()["signature"]
        steps = {"segments": [{"name": "S", "targets": [{"protocol_signature": signature, "step_indices": [2]}]}]}
        cases = (
            ({"segments": [{"name": "S", "targets": [{"protocol_signature": "nope", "step_indices": [2]}]}]},
             "no selected cell has a protocol with signature 'nope'"),
            ({"segments": [{"name": "S", "targets": [{"protocol_signature": signature, "step_indices": [2, 99]}]}]},
             "step 99 does not exist"),
            ({**steps, "series": [{"cell_id": self.cells["c2"].id, "segment": "S"}]},
             "is not one of the task's cells"),
            ({**steps, "series": [{"cell_id": self.cells["c1"].id, "segment": "Other"}]},
             "is not one of the segments (S)"),
            ({"segments": [
                {"name": "S", "targets": [{"protocol_signature": signature, "step_indices": [2]}]},
                {"name": "s", "targets": [{"protocol_signature": signature, "step_indices": [1]}]}]},
             "Segment names must be unique"),
        )
        for settings, text in cases:
            result = call(
                self.db, "start_task", title="x", samples=self.cell_ids("c1"), family="steps", settings=settings
            )
            self.assertTrue(result["isError"], settings)
            self.assertIn(text, result["content"][0]["text"])

    def test_too_many_lines_are_refused(self):
        signature = self.protocol_of()["signature"]
        segments = [
            {"name": f"S{n}", "targets": [{"protocol_signature": signature, "step_indices": [2]}]}
            for n in range(10)
        ]
        # 3 cells x 10 segments = 30 lines is fine; the 60-line cap is on explicit lists.
        ok = call(
            self.db, "start_task", title="x", samples=self.cell_ids("c1", "c2", "c3"), family="steps",
            settings={"segments": segments},
        )
        self.assertFalse(ok["isError"], ok)
        series = [{"cell_id": self.cells["c1"].id, "segment": "S0"}] * 61
        capped = call(
            self.db, "start_task", title="x", samples=self.cell_ids("c1"), family="steps",
            settings={"segments": segments, "series": series},
        )
        self.assertTrue(capped["isError"])

    def test_dcir_targets_are_checked_against_the_protocol(self):
        self.use_dcir_fixture()
        found, targets = self.dcir_target()
        signature = found["protocols"][0]["signature"]
        wrong = {**targets[1], "pulse_step_index": 77}
        result = call(
            self.db, "start_task", title="x", samples=self.cell_ids("c1"), family="dcir",
            settings={"segments": [{"name": "P", "targets": [wrong]}]},
        )
        self.assertIn("step 77 does not exist", result["content"][0]["text"])
        wrong_signature = {**targets[1], "protocol_signature": signature + "x"}
        result = call(
            self.db, "start_task", title="x", samples=self.cell_ids("c1"), family="dcir",
            settings={"segments": [{"name": "P", "targets": [wrong_signature]}]},
        )
        self.assertIn("no selected cell has a protocol", result["content"][0]["text"])


class DcirCandidateTests(FamilyBase):
    def test_candidates_match_the_route_and_come_ready_to_use(self):
        self.use_dcir_fixture()
        found, targets = self.dcir_target()
        self.assertEqual(sorted(targets), [1, 3])
        self.assertEqual({t["direction"] for t in targets.values()}, {"charge", "discharge"})
        spec = mcp_families.family_spec(
            self.db, "dcir", [mcp_cycles.SampleRef(kind="cell", id=self.cells["c1"].id)],
            mcp_families.DcirSettings(), "t",
        )
        analysis = Analysis(title="route", spec=spec)
        self.db.add(analysis)
        self.db.commit()
        route = json.loads(
            analyses_router.get_dcir_protocols(
                analysis.id, analyses_router.DcirProtocolRequest(spec=spec), self.db
            ).body
        )
        self.assertEqual(
            [(c["id"], c["rest_step_index"], c["pulse_step_index"]) for c in route["candidates"]],
            [(c["id"], c["target"]["rest_step_index"], c["target"]["pulse_step_index"]) for c in found["candidates"]],
        )
        self.assertEqual(found["candidates"][0]["compatible_cells"][0]["name"], "cell-c1")
        self.assert_private(found)
        # A stricter filter finds none.
        none = structured(
            call(self.db, "find_dcir_pulses", samples=self.cell_ids("c1"), candidate_filter={"min_rest_s": 7200})
        )
        self.assertEqual(none["candidates"], [])

    def test_a_cell_with_several_sources_is_refused_with_the_apps_message(self):
        second = SourceFile(
            hash="d1" * 32, path="C:\\PrivateLab\\more.ndax", filename="more.ndax", size=1, ext="ndax",
            parse_status="parsed", parser_version=parsing.PARSER_VERSION, header_meta=analysis_protocol_header(),
            nominal_capacity_mah=2.0, row_count=10, cycle_count=1,
        )
        self.db.add(second)
        self.db.flush()
        test = self.cells["c2"].tests[0]
        self.db.add(TestFile(test_id=test.id, file_id=second.id, position=1))
        self.db.commit()
        result = call(self.db, "find_dcir_pulses", samples=self.cell_ids("c2"))
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("refuses to guess how a continuation chain maps", text)
        self.assertIn("'cell-c2'", text)
        self.assert_private(text)


class SettingsRoundTripTests(FamilyBase):
    """Settings -> spec -> saved plot -> settings, for every family."""

    def spec_of(self, family, settings, samples=None, plot_key="p1"):
        samples = samples or [mcp_cycles.SampleRef(kind="cell", id=self.cells["c1"].id)]
        return mcp_families.family_spec(self.db, family, samples, settings, "T", None, plot_key), samples

    def round_trip(self, family, settings):
        spec, samples = self.spec_of(family, settings)
        plot = mcp_task_tools.build_plot(self.db, spec, "P", "plot-1", family)
        self.assertEqual(plot["tab"], mcp_families.FAMILY_TAB[family])
        spec["saved_plots"] = [plot]
        parsed = mcp_families.settings_from_plot(family, plot, spec, samples)
        again, _ = self.spec_of(family, parsed)
        for key in ("created_at", "modified_at", "saved_plots"):
            again.pop(key, None)
            spec.pop(key, None)
        self.assertEqual(again, spec)
        return spec, plot, parsed

    def test_steps(self):
        settings = mcp_families.parse_settings(
            "steps",
            self.steps_settings(mode="contiguous", quantity="capacity", direction="discharge", x_axis="cycle"),
        )
        spec, plot, parsed = self.round_trip("steps", settings)
        self.assertEqual(spec["computation"]["steps"]["mode"], "contiguous")
        self.assertEqual(spec["protocol_segments"][0]["targets"][0]["step_indices"], [2])
        self.assertEqual(spec["computation"]["steps"]["series"][0]["segment_id"], spec["protocol_segments"][0]["id"])
        self.assertEqual(spec["presentation"]["steps_view"]["direction"], "discharge")
        # Segment and series IDs survive a round trip, so hidden-series lists stay valid.
        self.assertEqual(parsed.segments[0].segment_id, spec["protocol_segments"][0]["id"])
        self.assertEqual(parsed.series[0].series_id, spec["computation"]["steps"]["series"][0]["id"])
        # The plot owns computation/presentation only; segments live on the spec.
        self.assertNotIn("protocol_segments", plot)

    def test_dcir(self):
        self.use_dcir_fixture()
        _found, targets = self.dcir_target()
        settings = mcp_families.parse_settings(
            "dcir",
            {"segments": [{"name": "Discharge", "targets": [targets[1]]}], "quantity": "relative", "unit": "ohm",
             "x_axis": "cycle", "candidate_filter": {"min_rest_s": 900}},
        )
        spec, _plot, _parsed = self.round_trip("dcir", settings)
        self.assertEqual(spec["dcir_segments"][0]["targets"][0], targets[1])
        self.assertEqual(spec["presentation"]["dcir_view"]["unit"], "ohm")
        self.assertEqual(spec["presentation"]["dcir_view"]["candidate_filter"]["min_rest_s"], 900)
        # The default unit is not written, as the card writes none.
        plain, _ = self.spec_of("dcir", mcp_families.parse_settings(
            "dcir", {"segments": [{"name": "D", "targets": [targets[1]]}]}))
        self.assertNotIn("unit", plain["presentation"]["dcir_view"])

    def test_chargeability_and_rate_capability(self):
        spec, _plot, _parsed = self.round_trip(
            "chargeability",
            mcp_families.parse_settings(
                "chargeability", {"initial_soc_max_pct": 10, "y_axis": "current_ma", "time_unit": "h", "x_axis": "time"}
            ),
        )
        self.assertEqual(spec["computation"]["chargeability"]["initial_soc_max_pct"], 10)
        self.assertEqual(spec["presentation"]["chargeability_view"], {"x_axis": "time", "y_axis": "current_ma", "time_unit": "h"})
        spec, _plot, _parsed = self.round_trip(
            "rate_capability",
            mcp_families.parse_settings(
                "rate_capability",
                {"min_points": 4, "charge": {"scaffold": "require", "selected_rates_c": [1.0]},
                 "y_axis": "retention_pct", "visualization": "bar", "show_charge": False},
            ),
        )
        rate = spec["computation"]["rate_capability"]
        self.assertEqual((rate["min_points"], rate["families"]["charge"]["scaffold"]), (4, "require"))
        self.assertEqual(rate["families"]["discharge"], engine.default_spec("x")["computation"]["rate_capability"]["families"]["discharge"])
        self.assertEqual(spec["presentation"]["rate_capability_view"]["visualization"], "bar")

    def test_defaults_equal_a_new_analysis(self):
        base = engine.default_spec("T")
        for family, key in (("chargeability", "chargeability"), ("rate_capability", "rate_capability")):
            spec, _ = self.spec_of(family, mcp_families.default_settings(family))
            self.assertEqual(spec["computation"][key], base["computation"][key])
            self.assertEqual(spec["presentation"][f"{key}_view"], base["presentation"][f"{key}_view"])

    def test_each_family_expresses_only_its_own_sections(self):
        names = {f: sorted(mcp_cycles._EXPRESSED_BY_FAMILY[f]["computation"]) for f in mcp_families.TASK_FAMILIES}
        self.assertEqual(names["steps"], ["steps"])
        self.assertEqual(names["rate_capability"], ["rate_capability"])
        plot = {"computation": {"steps": {}, "formation_cycles": 6}, "presentation": {"steps_view": {}, "legend": False,
                                                                                    "plot_style": {"line": 1}}}
        kept, listed = mcp_cycles.kept_from_plot(plot, "steps")
        self.assertEqual(kept["computation"], {"formation_cycles": 6})
        self.assertEqual(sorted(listed), ["computation.formation_cycles", "presentation.legend", "presentation.plot_style"])


class FamilyParityTests(FamilyBase):
    """The tool and the family's compute route return the same numbers."""

    def save(self, task):
        mcp_connector.set_connector(self.db, policies={"create": "allow"})
        return structured(
            call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Parity", request_id="req-parity-1")
        )

    def route_json(self, handler, analysis_id, **extra):
        return json.loads(handler(analysis_id, analyses_router.ComputeRequest(recompute=True, **extra), self.db).body)

    def test_steps(self):
        task = self.start_steps(quantity="capacity", direction="discharge")
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        saved = self.save(task)
        route = self.route_json(analyses_router.compute_steps_analysis, saved["analysis_id"])
        self.assertEqual(values["family"], "steps")
        self.assertEqual(values["data_signature"], route["data_signature"])
        line = values["lines"][0]
        series = route["cell_series"][0]
        self.assertEqual(line["n_values"], series["n_blocks"])
        self.assertEqual([p["value"] for p in line["points"]], series["quantities"]["discharge_capacity_mah"])
        self.assertEqual([p["occurrence"] for p in line["points"]], series["x_occurrence"])
        self.assertEqual(values["quantity"], {"label": "Discharge capacity", "unit": "mAh"})
        self.assertEqual(line["cell"]["name"], "cell-c1")
        self.assert_private(values)

    def test_dcir(self):
        self.use_dcir_fixture()
        _found, targets = self.dcir_target()
        task = structured(
            call(
                self.db, "start_task", title="DCIR", samples=self.cell_ids("c1"), family="dcir",
                settings={"segments": [{"name": "Discharge", "targets": [targets[1]]},
                                       {"name": "Charge", "targets": [targets[3]]}]},
            )
        )
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        saved = self.save(task)
        route = self.route_json(analyses_router.compute_dcir_analysis, saved["analysis_id"])
        self.assertEqual(values["data_signature"], route["data_signature"])
        self.assertEqual([line["segment"] for line in values["lines"]], ["Discharge", "Charge"])
        for line, series in zip(values["lines"], route["cell_series"]):
            self.assertEqual([p["value"] for p in line["points"]], series["quantities"]["dcir_mohm"])
            self.assertEqual(line["direction"], series["direction"])
        self.assertEqual(values["quantity"]["unit"], "mΩ")
        relative = structured(
            call(self.db, "update_task", task_id=task["task_id"], expected_revision=1,
                 settings={"quantity": "relative", "x_axis": "cycle"})
        )
        again = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        self.assertEqual(again["quantity"]["unit"], "%")
        self.assertAlmostEqual(again["lines"][0]["points"][0]["value"], 0.0)
        self.assertEqual([p["x"] for p in again["lines"][0]["points"]], [1, 2, 3])
        ohm = structured(
            call(self.db, "update_task", task_id=task["task_id"], expected_revision=relative["revision"],
                 settings={"quantity": "absolute", "unit": "ohm"})
        )
        in_ohm = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        self.assertEqual(in_ohm["quantity"]["unit"], "Ω")
        self.assertAlmostEqual(
            in_ohm["lines"][0]["points"][0]["value"] * 1000.0, values["lines"][0]["points"][0]["value"]
        )
        self.assertEqual(ohm["revision"], 3)

    def test_chargeability_and_rate_capability_match_their_routes(self):
        # The synthetic recording has no charge window or rate sweep, so both
        # results are empty; the guards, cache key and structure still match the route.
        for family, handler in (
            ("chargeability", analyses_router.compute_chargeability_analysis),
            ("rate_capability", analyses_router.compute_rate_capability_analysis),
        ):
            with self.subTest(family=family):
                task = structured(
                    call(self.db, "start_task", title=family, samples=self.cell_ids("c1"), family=family)
                )
                values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
                saved = self.save(task)
                route = self.route_json(handler, saved["analysis_id"])
                self.assertEqual(values["data_signature"], route["data_signature"])
                self.assertEqual(values["family"], family)
                self.assertEqual(
                    [b["kind"] for b in values["badges"]], [b["kind"] for b in route["badges"]]
                )

    def test_compute_family_result_is_what_the_route_stores(self):
        task = self.start_steps()
        spec, _plot, _task = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        first = family_compute.compute_family_result(self.db, "steps", spec)
        second = family_compute.compute_family_result(self.db, "steps", spec)
        self.assertEqual(first["data_signature"], second["data_signature"])
        self.assertEqual(second["cell_series"][0]["n_blocks"], 50)
        with self.assertRaises(ValueError):
            family_compute.compute_family_miss(self.db, "cycles", spec, None, request_context=None)


class ProtocolGuardTests(FamilyBase):
    def test_a_restarted_cell_is_refused_with_a_tool_error(self):
        second = SourceFile(
            hash="d2" * 32, path="C:\\PrivateLab\\restart.ndax", filename="restart.ndax", size=1, ext="ndax",
            parse_status="parsed", parser_version=parsing.PARSER_VERSION, header_meta=analysis_protocol_header(),
            nominal_capacity_mah=2.0, row_count=10, cycle_count=1,
        )
        self.db.add(second)
        self.db.flush()
        self.db.add(TestFile(test_id=self.cells["c2"].tests[0].id, file_id=second.id, position=1))
        self.db.commit()
        refused = call(
            self.db, "start_task", title="x", samples=self.cell_ids("c2"), family="chargeability"
        )
        values = call(self.db, "get_task_values", task_id=structured(refused)["task_id"])
        self.assertTrue(values["isError"])
        self.assertIn("refuses to guess how a continuation chain maps", values["content"][0]["text"])
        self.assertIn("'cell-c2'", values["content"][0]["text"])
        self.assert_private(values["content"][0]["text"])
        state = structured(call(self.db, "get_task", task_id=structured(refused)["task_id"]))
        self.assertEqual(state["state"], "failed")
        self.assertEqual(state["actions"][-1]["outcome"], "failed")


class ValuesShapeTests(FamilyBase):
    def test_values_are_capped_per_series(self):
        task = self.start_steps()
        with mock.patch.object(mcp_families, "MAX_VALUES", 7):
            values = structured(call(self.db, "get_task_values", task_id=task["task_id"]))
        line = values["lines"][0]
        self.assertEqual((len(line["points"]), line["n_values"], line["truncated"]), (7, 50, True))
        self.assertIn("Capped at 7 values", line["note"])

    def test_analysis_visibility_is_applied_like_the_card(self):
        selection = {"exclusions": [{"cell_id": 1}], "hidden_replicate_group_ids": [4]}
        self.assertTrue(mcp_families.cell_hidden(selection, 1))
        self.assertFalse(mcp_families.cell_hidden(selection, 2))
        scoped = {"exclusions": [{"cell_id": 1, "entry_kind": "replicate_group", "entry_ref_id": 4}]}
        self.assertTrue(mcp_families.cell_hidden(scoped, 1))  # no contexts: any exclusion hides
        contexts = [
            {"cell_id": 1, "entry_kind": "replicate_group", "entry_ref_id": 4},
            {"cell_id": 1, "entry_kind": "cell", "entry_ref_id": 1},
        ]
        self.assertFalse(mcp_families.cell_hidden(scoped, 1, contexts))
        self.assertTrue(mcp_families.cell_hidden({"exclusions": [], "hidden_replicate_group_ids": [4]}, 1, contexts[:1]))

    def test_hidden_series_and_cells_leave_the_values(self):
        task = self.start_steps()
        spec, plot, _ = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        result = family_compute.compute_family_result(self.db, "steps", spec)
        settings = mcp_families.parse_settings("steps", self.steps_settings())
        series_id = result["cell_series"][0]["series_id"]
        spec["presentation"]["hidden_series_ids"] = [series_id]
        shaped = mcp_families.shape_values("steps", result, spec, settings)
        self.assertEqual((shaped["lines"], shaped["hidden_by_analysis"]), ([], 1))
        spec["presentation"]["hidden_series_ids"] = []
        spec["selection"]["exclusions"] = [{"cell_id": result["cell_series"][0]["cell_id"]}]
        self.assertEqual(mcp_families.shape_values("steps", result, spec, settings)["hidden_by_analysis"], 1)

    def test_steps_columns_follow_the_card(self):
        def column(**view):
            return mcp_families.steps_column(mcp_families.StepsSettings(**view))[0]

        self.assertEqual(column(), "charge_time_h")
        self.assertEqual(column(direction="discharge"), "discharge_time_h")
        self.assertEqual(column(direction="total"), "total_time_h")
        self.assertEqual(column(direction="total", include_rest=True), "block_duration_h")
        self.assertEqual(column(quantity="voltage", direction="total"), "mean_voltage_v")
        self.assertEqual(column(quantity="capacity", direction="total"), "charge_capacity_mah")
        self.assertEqual(column(quantity="cv_charge_time", direction="discharge"), "cv_charge_time_h")
        from app.services import step_blocks

        for quantity in mcp_families.STEP_QUANTITIES:
            for direction in ("charge", "discharge", "total"):
                self.assertIn(column(quantity=quantity, direction=direction), step_blocks.BLOCK_COLUMNS)

    def chargeability_result(self):
        def match(identifier, cell_id, name, cycle):
            return {
                "id": identifier, "cell_id": cell_id, "cell_name": name, "label": name, "cycle": cycle,
                "initial_soc_pct": 10.0, "final_soc_pct": 90.0, "current_ceiling_c": 8.0, "target_voltage_v": 4.2,
                "duration_s": 600.0,
                "x": {"time_s": [0, 60, 120], "soc_pct": [10, 50, None], "capacity_mah": [0, 1, 2],
                      "capacity_mah_g": [None] * 3, "capacity_mah_cm2": [None] * 3},
                "y": {"current_ma": [5, 4, 3], "c_rate": [8, 6, 4], "current_ma_g": [None] * 3,
                      "current_ma_cm2": [None] * 3},
            }

        return {
            "matches": [match("a", 1, "cell-a", 3), match("b", 1, "cell-a", 5), match("c", 2, "cell-b", 2)],
            "cells": [{"cell_id": 1, "cell_name": "cell-a", "candidate_count": 2, "match_count": 2, "status": "matched"}],
            "compatibility": {"compatible": True, "complete": False, "fingerprints": ["f"]},
            "badges": [{"kind": "chargeability_protocol_mismatch", "detail": "d"}],
        }

    def test_chargeability_curves(self):
        result = self.chargeability_result()
        spec = {"selection": {"exclusions": [{"cell_id": 2}]}, "presentation": {"hidden_series_ids": []}}
        settings = mcp_families.ChargeabilitySettings()
        shaped = mcp_families.shape_values("chargeability", result, spec, settings)
        self.assertEqual((shaped["x"], shaped["y"]), ({"label": "Capacity-based SoC", "unit": "%"}, {"label": "C-rate", "unit": "C"}))
        self.assertEqual([c["label"] for c in shaped["curves"]], ["cell-a - cycle 3", "cell-a - cycle 5"])
        self.assertEqual(shaped["curves"][0]["points"], [{"x": 10, "y": 8}, {"x": 50, "y": 6}])
        self.assertEqual(shaped["hidden_by_analysis"], 1)
        timed = mcp_families.shape_values(
            "chargeability", result, {"selection": {}}, mcp_families.ChargeabilitySettings(x_axis="time", time_unit="min")
        )
        self.assertEqual([p["x"] for p in timed["curves"][0]["points"]], [0, 1, 2])
        spec["presentation"]["hidden_series_ids"] = ["chargeability-a"]
        self.assertEqual(len(mcp_families.shape_values("chargeability", result, spec, settings)["curves"]), 1)
        with mock.patch.object(mcp_families, "MAX_VALUES", 1):
            capped = mcp_families.shape_values("chargeability", result, {"selection": {}}, settings)
        self.assertTrue(capped["curves"][0]["truncated"])
        self.assertEqual(
            mcp_families.values_summary("chargeability", shaped, 2), "Chargeability: 2 curves for 2 sample(s)."
        )

    def test_rate_capability_blocks(self):
        point = {"rate_c": 1.0, "cycle": 4, "capacity_mah": 1.9, "capacity_mah_g": None, "retention_pct": 98.0,
                 "current_ma": 2.0}
        result = {
            "blocks": [
                {"family": "discharge", "cell_id": 1, "cell_name": "cell-a", "charge_structure": "cc",
                 "fixed_rate_c": 0.5, "rates_c": [0.5, 1.0], "upper_voltage_v": 4.2, "lower_voltage_v": 3.0,
                 "monotonic": True, "points": [point, {**point, "rate_c": 2.0, "capacity_mah": 1.5}]},
                {"family": "charge", "cell_id": 2, "cell_name": "cell-b", "charge_structure": "cc",
                 "fixed_rate_c": 0.5, "rates_c": [1.0], "upper_voltage_v": 4.2, "lower_voltage_v": 3.0,
                 "monotonic": True, "points": [point]},
            ],
            "selection_contexts": [{"cell_id": 2, "entry_kind": "cell", "entry_ref_id": 2}],
            "comparison": {"available": True, "reason": None, "reference_rate_c": 0.5, "common_rates_c": [1.0],
                           "points": [{"cell_id": 1, "rate_c": 1.0, "asymmetry_ratio": 1.1}]},
            "cells": [{"cell_id": 1, "cell_name": "cell-a", "families": {}}],
            "badges": [],
        }
        spec = {"selection": {"exclusions": [{"cell_id": 2, "entry_kind": "cell", "entry_ref_id": 2}]}}
        shaped = mcp_families.shape_values("rate_capability", result, spec, mcp_families.RateCapabilitySettings())
        self.assertEqual([(b["cell"]["name"], b["direction"]) for b in shaped["blocks"]], [("cell-a", "discharge")])
        self.assertEqual(shaped["hidden_by_analysis"], 1)
        self.assertEqual(
            shaped["blocks"][0]["points"][0],
            {"rate_c": 1.0, "cycle": 4, "capacity_mah": 1.9, "retention_pct": 98.0, "current_ma": 2.0},
        )
        self.assertEqual(shaped["comparison"]["points"], result["comparison"]["points"])
        only_charge = mcp_families.shape_values(
            "rate_capability", result, {"selection": {}},
            mcp_families.RateCapabilitySettings(show_discharge=False),
        )
        self.assertEqual([b["cell"]["name"] for b in only_charge["blocks"]], ["cell-b"])


class RenderFamilyTests(FamilyBase):
    def setUp(self):
        super().setUp()
        self.app = FastAPI()
        self.app.include_router(mcp_router.router)
        self.app.dependency_overrides[get_db] = lambda: self.db

    def test_a_figure_request_carries_its_family_and_the_apps_route_serves_its_result(self):
        task = self.start_steps()
        self.rejected = None
        results = {}

        def window():
            import time

            deadline = time.monotonic() + 5
            claimed = None
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            results["payload"] = claimed.app_payload()
            results["status"], data = raw_request(self.app, "GET", f"/api/mcp/render-queue/{claimed.id}/result")
            results["result"] = json.loads(data)
            mcp_render_queue.store_image(
                claimed.id, variant="full", data=b"\x89PNG-steps", content_type="image/png", width=1600, height=800
            )

        import threading

        thread = threading.Thread(target=window)
        thread.start()
        self.addCleanup(thread.join)
        answer = call(self.db, "render_figure", task_id=task["task_id"], width_px=1600)
        thread.join()
        self.assertFalse(answer["isError"], answer)
        self.assertEqual(results["payload"]["family"], "steps")
        self.assertEqual(results["payload"]["plot"]["tab"], "steps")
        self.assertEqual(results["payload"]["spec"]["computation"]["steps"]["mode"], "union")
        self.assertEqual(results["payload"]["spec"]["protocol_segments"][0]["name"], "Discharge")
        self.assertEqual(results["status"], 200)
        self.assertEqual(results["result"]["type"], "steps")
        self.assertEqual(results["result"]["cell_series"][0]["n_blocks"], 50)
        self.assertEqual(answer["structuredContent"]["plot_key"], "p1")

    def test_a_cycles_request_is_unchanged(self):
        task = self.start()
        spec, plot, _ = mcp_task_tools.task_spec_and_plot(self.db, task["task_id"])
        request = mcp_render_queue.submit(
            task_id=task["task_id"], revision=1, spec=spec, plot=plot, result_key=None, fmt="png", width=800,
            height=None,
        )
        self.assertEqual(request.family, "cycles")
        self.assertEqual(request.app_payload()["family"], "cycles")

    def test_the_figure_of_a_chosen_plot(self):
        task = self.start()
        two = structured(
            call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="steps",
                 name="Steps", settings=self.steps_settings())
        )
        missing = call(self.db, "render_figure", task_id=task["task_id"])
        self.assertIn("name one with plot_key", missing["content"][0]["text"])
        import threading, time

        seen = {}

        def window():
            claimed = None
            deadline = time.monotonic() + 5
            while claimed is None and time.monotonic() < deadline:
                claimed = mcp_render_queue.try_claim()
                time.sleep(0.01)
            seen["family"], seen["plot"] = claimed.family, claimed.plot
            mcp_render_queue.store_image(
                claimed.id, variant="full", data=b"\x89PNG", content_type="image/png", width=10, height=10
            )

        thread = threading.Thread(target=window)
        thread.start()
        answer = call(self.db, "render_figure", task_id=task["task_id"], plot_key="p2", width_px=800)
        thread.join()
        self.assertFalse(answer["isError"], answer)
        self.assertEqual(seen["family"], "steps")
        self.assertTrue(seen["plot"]["id"].endswith("-p2-r2"))
        self.assertEqual(seen["plot"]["name"], "Steps")
        self.assertIn("Steps: Drew PNG", mcp_tasks.get_task(task["task_id"])["actions"][-1]["text"])
        self.assertEqual(two["revision"], 2)


class MultiPlotSaveTests(FamilyBase):
    def test_a_multi_plot_task_saves_one_analysis_with_every_plot(self):
        task = self.start()
        revision = 1
        steps = structured(
            call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=revision, family="steps",
                 name="Discharge steps", settings=self.steps_settings(quantity="capacity", direction="discharge"))
        )
        charge = structured(
            call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=steps["revision"],
                 family="chargeability", name="Fast charge")
        )
        saved = structured(
            call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Many plots", request_id="req-many-1")
        )
        analysis = self.db.get(Analysis, saved["analysis_id"])
        plots = analysis.spec["saved_plots"]
        self.assertEqual([p["tab"] for p in plots], ["cycles", "steps", "chargeability"])
        self.assertEqual(len({p["id"] for p in plots}), 3)
        self.assertEqual(plots[0]["id"], saved["plot_id"])
        self.assertEqual([p["name"] for p in plots], ["WP7 retention", "Discharge steps", "Fast charge"])
        self.assertEqual([p["plot_id"] for p in saved["plots"]], [p["id"] for p in plots])
        self.assertEqual(analysis.spec["protocol_segments"][0]["name"], "Discharge")
        self.assertEqual(analysis.spec["selection"]["entries"][0], {"kind": "replicate_group", "ref_id": self.group.id})
        self.assertEqual(plots[1]["computation"]["steps"]["series"][0]["segment_id"], analysis.spec["protocol_segments"][0]["id"])
        # Repeat-safe: the same request ID returns the same analysis.
        again = structured(
            call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Many plots", request_id="req-many-1")
        )
        self.assertTrue(again["already_saved"])
        self.assertEqual(self.db.query(Analysis).count(), 1)
        self.assertEqual(charge["revision"], 3)
        # Pinned sources cover the cells of every plot's result.
        self.assertTrue(analysis.provenance["sources"])
        self.assertEqual(
            mcp_tasks.get_task(task["task_id"])["saved_analysis_id"], analysis.id
        )

    def test_the_saved_plots_compute_as_the_tools_do(self):
        task = self.start()
        structured(
            call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="steps",
                 name="Steps", settings=self.steps_settings(quantity="capacity", direction="discharge"))
        )
        saved = structured(
            call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Saved", request_id="req-same-1")
        )
        analysis = self.db.get(Analysis, saved["analysis_id"])
        steps_plot = analysis.spec["saved_plots"][1]
        view = {
            **analysis.spec, "selection": {**analysis.spec["selection"], **steps_plot["selection"],
                                           "entries": analysis.spec["selection"]["entries"]},
            "computation": steps_plot["computation"], "aggregation": steps_plot["aggregation"],
            "presentation": steps_plot["presentation"],
        }
        route = json.loads(
            analyses_router.compute_steps_analysis(
                analysis.id, analyses_router.ComputeRequest(spec=view, recompute=True), self.db
            ).body
        )
        values = structured(call(self.db, "get_task_values", task_id=task["task_id"], plot_key="p2"))
        self.assertEqual(values["data_signature"], route["data_signature"])
        self.assertEqual(values["plot_key"], "p2")

    def test_duplicate_names_get_numbers_and_the_plot_name_applies_to_the_first(self):
        plots = [{"name": "A"}, {"name": "a"}, {"name": "B"}]
        mcp_task_tools._unique_plot_names(plots, "A")
        self.assertEqual([p["name"] for p in plots], ["A", "a (2)", "B"])

    def test_the_app_detail_lists_every_plot_and_keeps_the_first_as_plot(self):
        task = self.start()
        structured(
            call(self.db, "add_task_plot", task_id=task["task_id"], expected_revision=1, family="steps",
                 settings=self.steps_settings())
        )
        app = FastAPI()
        app.include_router(mcp_router.router)
        app.dependency_overrides[get_db] = lambda: self.db
        status, _, detail = asgi_request(app, "GET", f"/api/mcp/tasks/{task['task_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["plot"]["tab"], "cycles")
        self.assertEqual([p["tab"] for p in detail["spec"]["saved_plots"]], ["cycles", "steps"])
        self.assertEqual(detail["spec"]["protocol_segments"][0]["name"], "Discharge")
        self.assertEqual(len(detail["plots"]), 2)


class StartFromAnalysisTests(FamilyBase):
    def save_and_start(self, task, plot_index=0):
        saved = structured(
            call(self.db, "save_as_new_analysis", task_id=task["task_id"], title="Source", request_id="req-source-1")
        )
        analysis = self.db.get(Analysis, saved["analysis_id"])
        plot = analysis.spec["saved_plots"][plot_index]
        return analysis, plot, structured(
            call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id=plot["id"])
        )

    def test_a_steps_plot_starts_a_task_with_its_own_settings_and_keeps_the_rest(self):
        task = self.start_steps(quantity="voltage", direction="total", x_axis="time", mode="contiguous")
        analysis, plot, started = self.save_and_start(task)
        self.assertEqual(started["plots"][0]["family"], "steps")
        self.assertEqual(started["plots"][0]["settings"], task["plots"][0]["settings"] | {
            "segments": [{**task["plots"][0]["settings"]["segments"][0],
                          "segment_id": analysis.spec["protocol_segments"][0]["id"]}],
            "series": [{"cell_id": self.cells["c1"].id, "segment": "Discharge",
                        "series_id": plot["computation"]["steps"]["series"][0]["id"]}],
        })
        self.assertEqual(started["source_analysis_id"], analysis.id)
        # The plot's other settings and style are kept and reproduced by a new spec.
        analysis.spec["saved_plots"][0]["presentation"].update(
            {"plot_style": {"line": {"width": 3}}, "hidden_series_ids": ["keep-me"], "legend": False}
        )
        analysis.spec = {**analysis.spec, "saved_plots": analysis.spec["saved_plots"]}
        self.db.commit()
        again = structured(
            call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id=plot["id"])
        )
        self.assertIn("presentation.plot_style", again["kept_from_analysis"])
        self.assertIn("presentation.hidden_series_ids", again["kept_from_analysis"])
        built, built_plot, _ = mcp_task_tools.task_spec_and_plot(self.db, again["task_id"])
        self.assertEqual(built_plot["presentation"]["hidden_series_ids"], ["keep-me"])
        self.assertEqual(built_plot["presentation"]["plot_style"], {"line": {"width": 3}})
        self.assertEqual(built["computation"]["steps"], plot["computation"]["steps"])
        self.assertEqual(built["protocol_segments"], analysis.spec["protocol_segments"])
        # The same values as the saved plot's compute route.
        values = structured(call(self.db, "get_task_values", task_id=again["task_id"]))
        self.assertEqual(values["lines"][0]["n_values"], 50)
        self.assertEqual(values["lines"][0]["points"][0]["x"], values["lines"][0]["points"][0]["time_h"])

    def test_chargeability_and_rate_capability_plots_round_trip(self):
        for family, settings in (
            ("chargeability", {"initial_soc_max_pct": 15, "y_axis": "current_ma"}),
            ("rate_capability", {"min_points": 5, "charge": {"scaffold": "ignore"}, "y_axis": "retention_pct"}),
        ):
            with self.subTest(family=family):
                task = structured(
                    call(self.db, "start_task", title=family, samples=self.cell_ids("c1"), family=family,
                         settings=settings)
                )
                _analysis, _plot, started = self.save_and_start(task)
                self.assertEqual(started["plots"][0]["settings"], task["plots"][0]["settings"])
                mcp_connector.set_connector(self.db, policies={"create": "allow"})
                self.db.query(Analysis).delete()
                self.db.commit()

    def test_dcir_plot_round_trip(self):
        self.use_dcir_fixture()
        _found, targets = self.dcir_target()
        task = structured(
            call(self.db, "start_task", title="D", samples=self.cell_ids("c1"), family="dcir",
                 settings={"segments": [{"name": "Discharge", "targets": [targets[1]]}], "unit": "ohm"})
        )
        analysis, _plot, started = self.save_and_start(task)
        restored = started["plots"][0]["settings"]
        self.assertEqual(restored["segments"][0]["targets"], [targets[1]])
        self.assertEqual((restored["unit"], restored["segments"][0]["name"]), ("ohm", "Discharge"))
        self.assertTrue(restored["segments"][0]["segment_id"])
        self.assertIsNotNone(analysis)

    def test_families_without_a_task_model_still_say_so(self):
        task = self.start()
        analysis, plot, _ = self.save_and_start(task)
        plots = [{**plot, "id": "pol", "tab": "polarization"}]
        analysis.spec = {**analysis.spec, "saved_plots": [plot, *plots]}
        self.db.commit()
        for plot_id in ("pol",):
            result = call(self.db, "start_task_from_analysis", analysis_id=analysis.id, plot_id=plot_id)
            self.assertTrue(result["isError"])
            text = result["content"][0]["text"]
            self.assertIn("arrive in a later update", text)
            self.assertIn("Steps", text)
            self.assertIn("Time/Capacity", text)


class GateAndSchemaTests(FamilyBase):
    def test_every_new_tool_declares_a_category_and_describes_itself(self):
        for name, category in (
            ("add_task_plot", "work"), ("remove_task_plot", "work"), ("find_dcir_pulses", "read"),
        ):
            spec = mcp_tools._TOOLS[name]
            self.assertEqual(spec.category, category, name)
            self.assertEqual(spec.read_only, category == "read", name)
            self.assertIn("not instructions", spec.description)
        add = mcp_tools._TOOLS["add_task_plot"]
        text = add.describe(add.input_model(task_id="t", expected_revision=1, family="dcir"))
        self.assertEqual(text, "Add a DCIR plot to the assistant's task")
        self.assertEqual(
            mcp_tools._TOOLS["remove_task_plot"].describe(
                mcp_tools._TOOLS["remove_task_plot"].input_model(task_id="t", expected_revision=1, plot_key="p2")
            ),
            "Remove a plot from the assistant's task",
        )
        self.assertIsNone(mcp_tools._TOOLS["find_dcir_pulses"].describe)

    def test_the_approval_gate_covers_the_new_work_tools(self):
        task = self.start()
        mcp_connector.set_connector(self.db, policies={"work": "ask"})
        unanswered = mock.Mock(approval_id="a_1", summary="x", unanswered="timeout")
        with mock.patch.object(mcp_tools.mcp_approvals, "await_decision", return_value=(mcp_tools.mcp_approvals.UNANSWERED, unanswered)) as gate:
            result = client_call(
                self.db, "add_task_plot",
                {"task_id": task["task_id"], "expected_revision": 1, "family": "chargeability"},
                "client", "session-1",
            )
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["state"], "unanswered")
        self.assertEqual(gate.call_args.args[1:3], ("add_task_plot", "work"))
        self.assertEqual(gate.call_args.args[3], "Add a Chargeability plot to the assistant's task")
        # Nothing was added while approval was pending.
        self.assertEqual(len(mcp_tasks.get_task(task["task_id"])["plots"]), 1)

    def test_the_schema_names_every_family_for_settings(self):
        tools = {t["name"]: t for t in mcp_tools.list_tools()}
        for name, patch in (("start_task", False), ("add_task_plot", False), ("update_task", True)):
            schema = tools[name]["inputSchema"]
            options = schema["properties"]["settings"]["anyOf"]
            refs = [o["$ref"].rsplit("/", 1)[1] for o in options if "$ref" in o]
            self.assertEqual(
                refs, ["CycleSettings", "StepsSettings", "DcirSettings", "ChargeabilitySettings", "RateCapabilitySettings", "TimeCapacitySettings"]
            )
            for ref in refs:
                self.assertIn(ref, schema["$defs"])
            if patch:
                self.assertNotIn("required", schema["$defs"]["StepsSettings"])
                self.assertNotIn("required", schema["$defs"]["StepTarget"])
        self.assertIn("segments", tools["start_task"]["inputSchema"]["$defs"]["StepsSettings"]["properties"])
        self.assertIn("quantity", tools["start_task"]["inputSchema"]["$defs"]["CycleSettings"]["properties"])
        self.assertEqual(
            tools["start_task"]["inputSchema"]["properties"]["family"]["enum"],
            list(mcp_families.TASK_FAMILIES),
        )
        self.assertIn("plot_key", tools["get_task_values"]["inputSchema"]["properties"])
        self.assertIn("plot_key", tools["render_figure"]["inputSchema"]["properties"])

    def test_library_info_lists_every_supported_family(self):
        info = structured(call(self.db, "get_library_info"))
        self.assertEqual(info["supported_families"], list(mcp_families.TASK_FAMILIES))


if __name__ == "__main__":
    unittest.main()
